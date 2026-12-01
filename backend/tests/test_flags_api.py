import secrets

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import get_league_store
from app.data.league_store import LeagueStore, LeagueStoreError
from app.main import app, limiter
from app.models.flags import MAX_FLAGS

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
