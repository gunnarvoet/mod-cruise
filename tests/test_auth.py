from datetime import UTC, datetime, timedelta

import pytest

from modcruise.auth import Sessions, Users, hash_password, verify_password
from modcruise.web.app import COOKIE


def test_password_hash_round_trip():
    h = hash_password("pw")
    assert h.startswith("scrypt$n=16384,r=8,p=1$")
    assert verify_password("pw", h) and not verify_password("x", h)
    assert hash_password("pw") != h  # fresh salt


def test_users_file(tmp_path):
    u = Users(tmp_path / "users.toml")
    assert u.names() == []
    u.add("gunnar", "pw")
    assert u.names() == ["gunnar"] and u.verify("gunnar", "pw") and not u.verify("gunnar", "no")
    assert not u.verify("nobody", "pw")
    with pytest.raises(ValueError):
        u.add("gunnar", "again")
    text = (tmp_path / "users.toml").read_text()
    assert "[[users]]" in text and 'name = "gunnar"' in text and "created = " in text
    u.remove("gunnar")
    assert u.names() == []
    with pytest.raises(ValueError):
        u.remove("gunnar")


def test_sessions_sign_verify_expire_and_tamper(tmp_path):
    s = Sessions(tmp_path / "session.key")
    assert (tmp_path / "session.key").stat().st_mode & 0o777 == 0o600
    t = datetime(2026, 11, 1, tzinfo=UTC)
    tok = s.issue("gunnar", t)
    assert s.verify(tok, t + timedelta(days=29)) == "gunnar"
    assert s.verify(tok, t + timedelta(days=31)) is None
    assert s.verify(tok[:-1] + ("0" if tok[-1] != "0" else "1"), t) is None
    assert s.verify("garbage", t) is None
    assert Sessions(tmp_path / "session.key").verify(tok, t) == "gunnar"  # key persists


def test_ship_mode_requires_login_for_edit_and_saves(ship_client, ship_cruise_dir, plan_json):
    Users(ship_cruise_dir / "users.toml").add("gunnar", "pw")
    r = ship_client.get("/edit", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login?next=/edit"
    assert ship_client.get("/login").status_code == 200
    body = {"plan": plan_json, "message": "m"}
    assert ship_client.post("/api/plan/save", json=body).status_code == 401
    assert (
        ship_client.put("/api/pod/notes", json={"day": "2027-03-01", "notes": "x"}).status_code
        == 401
    )
    wrong = ship_client.post("/login", data={"name": "gunnar", "password": "no", "next": "/edit"})
    assert wrong.status_code == 401 and "wrong name or password" in wrong.text
    r = ship_client.post(
        "/login",
        data={"name": "gunnar", "password": "pw", "next": "https://evil.example/"},
        follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"] == "/edit" and COOKIE in r.cookies
    assert ship_client.get("/edit").status_code == 200
    saved = ship_client.post("/api/plan/save", json=body).json()
    assert saved["meta"]["author"] == "gunnar"
    assert ship_client.get("/api/plan").status_code == 200  # reads stay open
    ship_client.post("/logout", follow_redirects=False)
    assert ship_client.get("/edit", follow_redirects=False).status_code == 303


def test_pages_are_revalidated_so_logout_takes_effect(ship_client, ship_cruise_dir):
    # without Cache-Control the browser may serve /edit from cache after logout
    Users(ship_cruise_dir / "users.toml").add("gunnar", "pw")
    ship_client.post("/login", data={"name": "gunnar", "password": "pw"})
    assert ship_client.get("/edit").headers["cache-control"] == "no-store"
    assert ship_client.get("/").headers["cache-control"] == "no-cache"
    assert ship_client.get("/static/app.js").headers["cache-control"] == "no-cache"


def test_login_next_keeps_relative_paths_only(ship_client, ship_cruise_dir):
    Users(ship_cruise_dir / "users.toml").add("g", "pw")
    r = ship_client.post(
        "/login",
        data={"name": "g", "password": "pw", "next": "/pod?day=2027-03-01"},
        follow_redirects=False,
    )
    assert r.headers["location"] == "/pod?day=2027-03-01"
    r = ship_client.post(
        "/login", data={"name": "g", "password": "pw", "next": "//evil"}, follow_redirects=False
    )
    assert r.headers["location"] == "/edit"


def test_login_page_escapes_next_and_error(ship_client, ship_cruise_dir):
    crafted = '/"><b id=x>injected</b>'
    r = ship_client.get("/login", params={"next": crafted})
    assert r.status_code == 200 and "<b id=x>" not in r.text and "&quot;&gt;&lt;b" in r.text
    Users(ship_cruise_dir / "users.toml").add("g", "pw")
    r = ship_client.post("/login", data={"name": "g", "password": "no", "next": crafted})
    assert r.status_code == 401 and "<b id=x>" not in r.text


def test_solo_mode_ignores_users(client, cruise_dir, plan_json):
    Users(cruise_dir / "users.toml").add("x", "y")
    assert client.get("/edit").status_code == 200
    saved = client.post("/api/plan/save", json={"plan": plan_json, "message": "m"}).json()
    assert saved["meta"]["author"] == "editor"


def test_removed_user_loses_access_without_a_new_key(ship_client, ship_cruise_dir, plan_json):
    users = Users(ship_cruise_dir / "users.toml")
    users.add("gunnar", "pw")
    ship_client.post("/login", data={"name": "gunnar", "password": "pw", "next": "/edit"})
    body = {"plan": plan_json, "message": "m"}
    assert ship_client.post("/api/plan/save", json=body).status_code == 200
    users.remove("gunnar")
    assert ship_client.post("/api/plan/save", json=body).status_code == 401
    assert ship_client.get("/edit", follow_redirects=False).status_code == 303
    assert ship_client.get("/api/plan").status_code == 200  # reads stay open


def test_sessions_issued_before_the_account_was_created_are_rejected(
    ship_client, ship_cruise_dir, plan_json
):
    # remove plus add is the password reset path; cookies from before the reset must die
    Users(ship_cruise_dir / "users.toml").add("gunnar", "pw")
    sessions = Sessions(ship_cruise_dir / "session.key")
    stale = sessions.issue("gunnar", datetime.now(UTC) - timedelta(hours=1))
    ship_client.cookies.set(COOKIE, stale)
    body = {"plan": plan_json, "message": "m"}
    assert ship_client.post("/api/plan/save", json=body).status_code == 401
    ship_client.cookies.clear()
    ship_client.post("/login", data={"name": "gunnar", "password": "pw", "next": "/edit"})
    assert ship_client.post("/api/plan/save", json=body).status_code == 200


def test_corrupt_users_file_rejects_instead_of_500(ship_client, ship_cruise_dir, plan_json):
    Users(ship_cruise_dir / "users.toml").add("gunnar", "pw")
    ship_client.post("/login", data={"name": "gunnar", "password": "pw", "next": "/edit"})
    (ship_cruise_dir / "users.toml").write_text("[[users]\nname = \n")
    body = {"plan": plan_json, "message": "m"}
    assert ship_client.post("/api/plan/save", json=body).status_code == 401
    r = ship_client.post("/login", data={"name": "gunnar", "password": "pw", "next": "/edit"})
    assert r.status_code == 401 and "wrong name or password" in r.text
    import tomllib

    before = (ship_cruise_dir / "users.toml").read_bytes()
    with pytest.raises(tomllib.TOMLDecodeError):
        Users(ship_cruise_dir / "users.toml").add("eve", "pw")
    assert (ship_cruise_dir / "users.toml").read_bytes() == before


def test_non_ascii_cookie_is_rejected_not_an_error(tmp_path):
    # Starlette decodes cookies as latin-1; compare_digest raises TypeError on non-ASCII str
    sessions = Sessions(tmp_path / "session.key")
    now = datetime(2027, 3, 1, 10, tzinfo=UTC)
    good = sessions.issue("t", now)
    payload = good.split(".")[0]
    assert sessions.parse(payload + ".éé", now) is None
    assert sessions.verify("é.é", now) is None
    assert sessions.parse(good, now) == ("t", now)


def test_row_without_hash_is_skipped_and_the_others_still_log_in(tmp_path, caplog):
    u = Users(tmp_path / "users.toml")
    u.add("gunnar", "pw")
    (tmp_path / "users.toml").write_text(
        (tmp_path / "users.toml").read_text() + '\n[[users]]\nname = "eve"\n'
    )
    with caplog.at_level("WARNING", logger="modcruise.auth"):
        assert u.names() == ["gunnar"] and u.verify("gunnar", "pw")
        assert u.names() == ["gunnar"]
    hits = [r.message for r in caplog.records]
    assert len(hits) == 1 and "skipped" in hits[0] and "nobody can log in" not in hits[0]


def test_hand_edited_rows_with_wrong_types_are_skipped(tmp_path, caplog):
    u = Users(tmp_path / "users.toml")
    u.add("gunnar", "pw")
    (tmp_path / "users.toml").write_text(
        (tmp_path / "users.toml").read_text()
        + '\n[[users]]\nname = "eve"\nhash = 5\n'
        + '\n[[users]]\nname = "bob"\nhash = "scrypt$n=1,r=1,p=1$AA$AA"\ncreated = "yesterday"\n'
        + '\n[[users]]\nname = "ann"\nhash = "scrypt$n=16384,r=8,p=1$AA$AA"\n'
        + 'created = "2026-10-21T10:00:00"\n'
    )
    with caplog.at_level("WARNING", logger="modcruise.auth"):
        assert u.names() == ["gunnar", "ann"]
        assert u.verify("gunnar", "pw") and not u.verify("eve", "x") and not u.verify("bob", "x")
        assert u.created("bob") is None and u.created("eve") is None
        assert u.created("ann") == datetime(2026, 10, 21, 10, tzinfo=UTC)
    hits = [r.message for r in caplog.records]
    assert len(hits) == 1 and "2 user row(s) skipped" in hits[0]


def test_toml_datetime_created_logs_in_and_survives_a_user_add(tmp_path):
    import re

    u = Users(tmp_path / "users.toml")
    u.add("alice", "pw")
    f = tmp_path / "users.toml"
    # a hand edit drops the quotes: a TOML datetime, which tomllib reads as datetime
    f.write_text(re.sub(r'created = "([^"]+)"', r"created = \1", f.read_text()))
    assert "created = 20" in f.read_text()
    assert u.names() == ["alice"] and u.verify("alice", "pw")
    assert u.created("alice") is not None and u.created("alice").tzinfo is not None
    u.add("bob", "pw2")
    assert u.names() == ["alice", "bob"] and u.verify("alice", "pw")


def test_user_add_and_remove_keep_an_unusable_row_verbatim(tmp_path):
    u = Users(tmp_path / "users.toml")
    u.add("alice", "pw")
    u.add("carol", "pw3")
    f = tmp_path / "users.toml"
    f.write_text(f.read_text() + '\n[[users]]\nname = "eve"\nhash = 5\n')
    u.add("bob", "pw2")
    assert u.names() == ["alice", "carol", "bob"]
    assert 'name = "eve"' in f.read_text() and "hash = 5" in f.read_text()
    u.remove("carol")
    assert u.names() == ["alice", "bob"]
    assert 'name = "eve"' in f.read_text()
