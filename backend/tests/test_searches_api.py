import secrets

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import get_league_store
from app.data.league_store import LeagueStore, LeagueStoreError
from app.main import app, limiter
from app.models.searches import MAX_SEARCH_PLAYERS, MAX_SEARCHES

client = TestClient(app)

RB2 = {"name": "RB2 targets", "filters": {"tags": ["committee_back", "snaps_rising"], "match": "all",
                                          "position": "RB", "query": ""},
       "players": ["rb1", "rb2"]}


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


def test_save_list_rename_and_delete(key):
    assert client.get("/searches", headers=headers(key)).json() == {"searches": [], "max_searches": MAX_SEARCHES}

    saved = client.post("/searches", headers=headers(key), json=RB2)
    assert saved.status_code == 201
    search = saved.json()
    assert search["name"] == "RB2 targets" and search["filters"] == RB2["filters"]
    assert search["players"] == ["rb1", "rb2"] and search["created"].endswith("Z")

    renamed = client.put(f"/searches/{search['id']}", headers=headers(key), json={"name": "  Handcuffs  "})
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Handcuffs"
    assert renamed.json()["filters"] == RB2["filters"]  # left alone

    refreshed = client.put(f"/searches/{search['id']}", headers=headers(key),
                           json={"filters": {"tags": ["slot"], "position": "WR"}, "players": ["wr1"]})
    assert refreshed.json()["filters"] == {"tags": ["slot"], "match": "all", "position": "WR", "query": ""}
    assert refreshed.json()["players"] == ["wr1"] and refreshed.json()["name"] == "Handcuffs"

    assert [s["name"] for s in client.get("/searches", headers=headers(key)).json()["searches"]] == ["Handcuffs"]
    assert client.delete(f"/searches/{search['id']}", headers=headers(key)).status_code == 204
    missing = client.delete(f"/searches/{search['id']}", headers=headers(key))
    assert missing.status_code == 404 and missing.json()["code"] == "search_not_found"


def test_filters_are_cleaned(key):
    body = {"name": "x", "filters": {"tags": ["slot", "slot", "deep_threat"], "query": "  amon   ra "}}
    search = client.post("/searches", headers=headers(key), json=body).json()
    assert search["filters"] == {"tags": ["slot", "deep_threat"], "match": "all", "position": None, "query": "amon ra"}


@pytest.mark.parametrize("body", [
    {"name": "", "filters": {}},
    {"name": "   ", "filters": {}},
    {"name": "x" * 41, "filters": {}},
    {"name": "x", "filters": {"tags": ["Not A Key"]}},
    {"name": "x", "filters": {"tags": ["t"] * 21}},
    {"name": "x", "filters": {"match": "some"}},
    {"name": "x", "filters": {"position": "LB"}},
    {"name": "x", "filters": {"query": "q" * 41}},
    {"name": "x", "filters": {"html": "<b>"}},
    {"name": "x", "filters": {}, "players": ["bad id"]},
    {"name": "x", "filters": {}, "players": ["p"] * (MAX_SEARCH_PLAYERS + 1)},
    {"name": "x"},
])
def test_bad_searches_are_refused(key, body):
    assert client.post("/searches", headers=headers(key), json=body).status_code == 422


def test_filters_and_players_change_together(key):
    search = client.post("/searches", headers=headers(key), json=RB2).json()
    resp = client.put(f"/searches/{search['id']}", headers=headers(key), json={"filters": {"tags": []}})
    assert resp.status_code == 422 and resp.json()["code"] == "invalid_search"


def test_searches_are_scoped_to_the_profile(key):
    other = secrets.token_urlsafe(32)
    search = client.post("/searches", headers=headers(key), json=RB2).json()
    assert client.get("/searches", headers=headers(other)).json()["searches"] == []
    assert client.put(f"/searches/{search['id']}", headers=headers(other), json={"name": "mine"}).status_code == 404
    assert client.delete(f"/searches/{search['id']}", headers=headers(other)).status_code == 404


def test_searches_need_a_profile_key():
    assert client.get("/searches").status_code == 401
    assert client.post("/searches", json=RB2).json()["code"] == "profile_key_required"


def test_bad_search_id_is_rejected(key):
    assert client.delete("/searches/short", headers=headers(key)).status_code == 422


def test_search_limit(key, no_rate_limits):
    for i in range(MAX_SEARCHES):
        assert client.post("/searches", headers=headers(key), json=dict(RB2, name=f"s{i}")).status_code == 201
    full = client.post("/searches", headers=headers(key), json=RB2)
    assert full.status_code == 409 and full.json()["code"] == "search_limit"


def test_server_wide_search_cap(key, tmp_path):
    store = LeagueStore(tmp_path / "small.db", max_searches_total=1)
    app.dependency_overrides[get_league_store] = lambda: store
    assert client.post("/searches", headers=headers(key), json=RB2).status_code == 201
    full = client.post("/searches", headers=headers(secrets.token_urlsafe(32)), json=RB2)
    assert full.status_code == 503 and full.json()["code"] == "searches_full"


def test_store_failure_is_a_503(key, tmp_path):
    class Broken(LeagueStore):
        def _run(self, work):
            raise LeagueStoreError("disk on fire")

    app.dependency_overrides[get_league_store] = lambda: Broken(tmp_path / "x.db")
    resp = client.get("/searches", headers=headers(key))
    assert resp.status_code == 503 and "disk on fire" not in resp.text


def test_saving_searches_is_rate_limited(key):
    limiter.reset()
    codes = [client.post("/searches", headers=headers(key), json=dict(RB2, name=f"s{i}")).status_code
             for i in range(MAX_SEARCHES)]
    assert codes.count(201) == MAX_SEARCHES  # 20 saves fit in the burst of 30
    codes = [client.delete("/searches/aaaaaaaaaaaa", headers=headers(key)).status_code for _ in range(15)]
    assert 429 in codes
    limiter.reset()


@pytest.mark.parametrize("body", [{}, {"name": None}, {"name": None, "filters": None, "players": None}])
def test_an_update_with_nothing_to_change_is_refused(key, body):
    search = client.post("/searches", headers=headers(key), json=RB2).json()
    resp = client.put(f"/searches/{search['id']}", headers=headers(key), json=body)
    assert resp.status_code == 422 and resp.json()["code"] == "invalid_search"


def test_name_length_counts_what_is_saved(key):
    spaced = "a" + " " * 45 + "b"  # 47 characters as sent, "a b" once cleaned
    saved = client.post("/searches", headers=headers(key), json=dict(RB2, name=spaced))
    assert saved.status_code == 201 and saved.json()["name"] == "a b"
    too_long = client.post("/searches", headers=headers(key), json=dict(RB2, name="x" * 41))
    assert too_long.status_code == 422 and "up to 40 characters" in too_long.text
    renamed = client.put(f"/searches/{saved.json()['id']}", headers=headers(key), json={"name": "  c   d  "})
    assert renamed.json()["name"] == "c d"


def test_a_saved_search_stays_readable_if_the_rules_tighten(key, tmp_path):
    import json
    import sqlite3

    store = LeagueStore(tmp_path / "old.db")
    app.dependency_overrides[get_league_store] = lambda: store
    search = client.post("/searches", headers=headers(key), json=RB2).json()
    # As if saved under an older, looser rule: more tags than are allowed today.
    conn = sqlite3.connect(tmp_path / "old.db")
    conn.execute("UPDATE searches SET filters = ? WHERE id = ?",
                 (json.dumps({"tags": [f"t{i}" for i in range(25)], "match": "all", "position": None, "query": ""}),
                  search["id"]))
    conn.commit()
    conn.close()
    listed = client.get("/searches", headers=headers(key))
    assert listed.status_code == 200 and len(listed.json()["searches"][0]["filters"]["tags"]) == 25
    renamed = client.put(f"/searches/{search['id']}", headers=headers(key), json={"name": "kept"})
    assert renamed.status_code == 200 and renamed.json()["name"] == "kept"
