import secrets

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import get_league_store
from app.data.league_store import LeagueStore, LeagueStoreError, owner_for
from app.main import app, limiter
from app.models.flags import MAX_FLAGS, MAX_NOTE

client = TestClient(app)


@pytest.fixture
def key():
    return secrets.token_urlsafe(32)


@pytest.fixture
def no_rate_limits():
    limiter.enabled = False
    yield
    limiter.enabled = True


def headers(key):
    return {"X-Profile-Key": key}


def test_flag_list_and_unflag(key):
    assert client.get("/flags", headers=headers(key)).json() == {"flags": [], "max_flags": MAX_FLAGS}

    first = client.put("/flags/wr1", headers=headers(key))
    assert first.status_code == 200
    assert [f["player_id"] for f in first.json()["flags"]] == ["wr1"]
    assert first.json()["flags"][0]["added"].endswith("Z")

    client.put("/flags/rb1", headers=headers(key))
    again = client.put("/flags/wr1", headers=headers(key))  # flagging twice keeps one entry
    assert sorted(f["player_id"] for f in again.json()["flags"]) == ["rb1", "wr1"]

    assert client.delete("/flags/wr1", headers=headers(key)).status_code == 204
    assert [f["player_id"] for f in client.get("/flags", headers=headers(key)).json()["flags"]] == ["rb1"]
    missing = client.delete("/flags/wr1", headers=headers(key))
    assert missing.status_code == 404 and missing.json()["code"] == "flag_not_found"


def test_flags_are_scoped_to_the_profile(key):
    other = secrets.token_urlsafe(32)
    client.put("/flags/te1", headers=headers(key))
    assert client.get("/flags", headers=headers(other)).json()["flags"] == []
    assert client.delete("/flags/te1", headers=headers(other)).status_code == 404


def test_flags_need_a_profile_key():
    assert client.get("/flags").status_code == 401
    assert client.put("/flags/wr1", headers={"X-Profile-Key": "short"}).json()["code"] == "profile_key_required"


def test_bad_player_id_is_rejected(key):
    assert client.put("/flags/bad%20id", headers=headers(key)).status_code == 422
    assert client.put(f"/flags/{'x' * 33}", headers=headers(key)).status_code == 422


def test_flag_limit(key, no_rate_limits):
    for i in range(MAX_FLAGS):
        assert client.put(f"/flags/p{i}", headers=headers(key)).status_code == 200
    full = client.put("/flags/one-more", headers=headers(key))
    assert full.status_code == 409 and full.json()["code"] == "flag_limit"
    assert client.put("/flags/p0", headers=headers(key)).status_code == 200  # already flagged: still fine


def test_store_failure_is_a_503(key, tmp_path):
    class Broken(LeagueStore):
        def _run(self, work):
            raise LeagueStoreError("disk on fire")

    app.dependency_overrides[get_league_store] = lambda: Broken(tmp_path / "x.db")
    resp = client.get("/flags", headers=headers(key))
    assert resp.status_code == 503 and "disk on fire" not in resp.text


def test_server_wide_flag_cap(key, tmp_path):
    app.dependency_overrides[get_league_store] = lambda: store
    store = LeagueStore(tmp_path / "small.db", max_flags_total=2)
    other = secrets.token_urlsafe(32)
    assert client.put("/flags/a", headers=headers(key)).status_code == 200
    assert client.put("/flags/b", headers=headers(other)).status_code == 200
    full = client.put("/flags/c", headers=headers(key))
    assert full.status_code == 503 and full.json()["code"] == "flags_full"


def test_unflagging_makes_room_under_the_server_wide_cap(key, tmp_path):
    store = LeagueStore(tmp_path / "small.db", max_flags_total=1)
    app.dependency_overrides[get_league_store] = lambda: store
    assert client.put("/flags/a", headers=headers(key)).status_code == 200
    assert client.put("/flags/b", headers=headers(key)).status_code == 503
    assert client.delete("/flags/a", headers=headers(key)).status_code == 204
    assert client.put("/flags/b", headers=headers(key)).status_code == 200


def note_of(resp, player_id):
    return next(f["note"] for f in resp.json()["flags"] if f["player_id"] == player_id)


def test_note_saves_edits_and_clears(key):
    flagged = client.put("/flags/wr1", headers=headers(key), json={"note": "  monitor\n after   bye "})
    assert flagged.status_code == 200 and note_of(flagged, "wr1") == "monitor after bye"

    # Flagging again without a body keeps the note; a body changes it.
    assert note_of(client.put("/flags/wr1", headers=headers(key)), "wr1") == "monitor after bye"
    assert note_of(client.put("/flags/wr1", headers=headers(key), json={"note": "starter"}), "wr1") == "starter"
    assert note_of(client.get("/flags", headers=headers(key)), "wr1") == "starter"

    for cleared in ({"note": ""}, {"note": "   "}, {"note": None}):
        client.put("/flags/wr1", headers=headers(key), json={"note": "x"})
        assert note_of(client.put("/flags/wr1", headers=headers(key), json=cleared), "wr1") is None
    # A body without `note` (an empty object) leaves it alone.
    client.put("/flags/wr1", headers=headers(key), json={"note": "keep"})
    assert note_of(client.put("/flags/wr1", headers=headers(key), json={}), "wr1") == "keep"


def test_unflagging_deletes_the_note(key):
    client.put("/flags/rb1", headers=headers(key), json={"note": "handcuff"})
    client.delete("/flags/rb1", headers=headers(key))
    assert note_of(client.put("/flags/rb1", headers=headers(key)), "rb1") is None


def test_long_or_unknown_note_fields_are_refused(key):
    long = client.put("/flags/wr1", headers=headers(key), json={"note": "x" * (MAX_NOTE + 1)})
    assert long.status_code == 422 and f"up to {MAX_NOTE} characters" in long.text
    assert client.put("/flags/wr1", headers=headers(key), json={"note": "x" * MAX_NOTE}).status_code == 200
    assert client.put("/flags/wr1", headers=headers(key), json={"nope": 1}).status_code == 422
    assert client.put("/flags/wr1", headers=headers(key), json={"note": 5}).status_code == 422


def test_note_is_stored_as_plain_text(key):
    script = '<img src=x onerror="alert(1)">'
    assert note_of(client.put("/flags/te1", headers=headers(key), json={"note": script}), "te1") == script


def test_flags_from_before_notes_get_the_column(tmp_path, key):
    import sqlite3

    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE flags (owner TEXT NOT NULL, player_id TEXT NOT NULL, added_at REAL NOT NULL, "
                 "PRIMARY KEY (owner, player_id))")
    conn.execute("INSERT INTO flags VALUES (?, 'wr1', 1.0)", (owner_for(key),))
    conn.commit()
    conn.close()
    store = LeagueStore(path)
    app.dependency_overrides[get_league_store] = lambda: store
    assert client.get("/flags", headers=headers(key)).json()["flags"][0]["note"] is None
    assert note_of(client.put("/flags/wr1", headers=headers(key), json={"note": "kept"}), "wr1") == "kept"


def test_notes_can_change_at_the_flag_limit(key, no_rate_limits):
    for i in range(MAX_FLAGS):
        client.put(f"/flags/p{i}", headers=headers(key))
    # An existing flag's note still saves; a note on someone new is a new flag, so it's refused.
    assert note_of(client.put("/flags/p0", headers=headers(key), json={"note": "still fine"}), "p0") == "still fine"
    full = client.put("/flags/new", headers=headers(key), json={"note": "x"})
    assert full.status_code == 409 and full.json()["code"] == "flag_limit"


def test_a_body_that_isnt_json_is_refused(key):
    resp = client.put("/flags/wr1", headers={**headers(key), "Content-Type": "application/json"}, content=b"note")
    assert resp.status_code in (400, 422)


def test_store_failure_message_doesnt_name_leagues(key, tmp_path):
    class Broken(LeagueStore):
        def _run(self, work):
            raise LeagueStoreError("disk on fire")

    app.dependency_overrides[get_league_store] = lambda: Broken(tmp_path / "x.db")
    resp = client.put("/flags/wr1", headers=headers(key))
    assert resp.json() == {"detail": "Your saved data can't be loaded or saved right now. Try again in a moment.",
                           "code": "leagues_unavailable"}
