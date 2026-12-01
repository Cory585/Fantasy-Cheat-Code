"""Weather and dome badges, the Vegas total, and the week's Game environment list."""

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import get_matchups
from app.data import db
from app.main import app
from app.models.trade import ScoringFormat
from app.services.game_environment import (
    PRECIP_CHANCE,
    SNOW_TEMP_F,
    WIND_MPH,
    Forecast,
    badges,
    environment,
    severity,
)
from app.services.matchups import Game, MatchupData, load_matchups

NOW = "2026-11-20T15:00:00+00:00"


def forecast(wind=5.0, chance=0.0, temp=60.0, indoor=False):
    return Forecast(indoor=indoor, temperature_f=temp, wind_mph=wind, precip_probability=chance, fetched_at=NOW)


def kinds(found):
    return [b.kind for b in found]


# ---------- Thresholds ----------

def test_wind_badge_starts_at_the_threshold():
    assert kinds(badges(forecast(wind=WIND_MPH - 0.1))) == []
    at = badges(forecast(wind=WIND_MPH))
    assert kinds(at) == ["wind"] and at[0].label == f"Wind {WIND_MPH} mph"
    assert "15+ mph" in at[0].detail


def test_rain_and_snow_start_at_the_chance_threshold():
    assert kinds(badges(forecast(chance=PRECIP_CHANCE - 1))) == []
    rain = badges(forecast(chance=70))
    assert kinds(rain) == ["rain"] and rain[0].label == "Rain 70%"
    snow = badges(forecast(chance=70, temp=SNOW_TEMP_F))
    assert kinds(snow) == ["snow"] and snow[0].label == "Snow 70%"
    assert kinds(badges(forecast(chance=70, temp=SNOW_TEMP_F + 1))) == ["rain"]
    assert kinds(badges(forecast(chance=70, temp=None))) == ["rain"]  # no temperature: not called snow


def test_wind_and_rain_together():
    assert kinds(badges(forecast(wind=22, chance=80))) == ["wind", "rain"]


@pytest.mark.parametrize("roof", ["dome", "closed", "Dome"])
def test_indoors_is_only_a_dome_badge_whatever_the_forecast(roof):
    assert kinds(badges(forecast(wind=40, chance=100), roof)) == ["dome"]
    assert kinds(badges(None, roof)) == ["dome"]  # known from the schedule without a forecast
    assert kinds(badges(forecast(wind=40, indoor=True))) == ["dome"]


@pytest.mark.parametrize("roof", ["open", "outdoors", None])
def test_outdoors_without_a_forecast_has_no_badges(roof):
    assert badges(None, roof) == []


def test_missing_values_dont_break_badges():
    assert badges(Forecast(False, None, None, None, NOW)) == []


def test_environment_carries_the_total_and_forecast_time_outdoors_only():
    outside = environment(forecast(), "outdoors", 47.5)
    assert outside.total == 47.5 and outside.forecast_at == NOW and outside.badges == []
    inside = environment(forecast(), "dome", 51.0)
    assert inside.forecast_at is None and kinds(inside.badges) == ["dome"]


def test_severity_orders_snow_over_rain_and_breaks_ties_on_wind():
    snow = forecast(chance=80, temp=20, wind=10)
    rain = forecast(chance=80, wind=10)
    windy_rain = forecast(chance=80, wind=14)
    score = {name: severity(environment(f, None, None), f)
             for name, f in {"snow": snow, "rain": rain, "windy_rain": windy_rain}.items()}
    assert score["snow"] > score["windy_rain"] > score["rain"] > 0
    assert severity(environment(None, "dome", None), None) == 0


# ---------- The week's games ----------

def week_data():
    def pair(home, away, week, total, favored_by, roof=None):
        return {home: {week: Game(week, away, True, False, total=total, favored_by=favored_by, roof=roof)},
                away: {week: Game(week, home, False, False, total=total,
                                  favored_by=-favored_by if favored_by is not None else None, roof=roof)}}

    schedule = {}
    for part in (pair("KC", "BUF", 11, 51.5, 2.5), pair("CHI", "GB", 11, 38.0, -3.0),
                 pair("DET", "MIN", 11, 49.0, 6.5, roof="dome"), pair("NYJ", "NE", 11, None, None)):
        for team, weeks in part.items():
            schedule.setdefault(team, {}).update(weeks)
    forecasts = {"CHI": {11: forecast(wind=24, chance=80, temp=28)}, "GB": {11: forecast(wind=24, chance=80, temp=28)},
                 "NYJ": {11: forecast(wind=18)}, "NE": {11: forecast(wind=18)}}
    return MatchupData(season=2026, schedule=schedule, forecasts=forecasts)


def test_week_lists_games_once_by_total_and_worst_weather_first():
    env = week_data().week_environment(11)
    assert [(g.away, g.home) for g in env.by_total] == [("BUF", "KC"), ("MIN", "DET"), ("GB", "CHI")]
    assert [g.home for g in env.weather] == ["CHI", "NYJ"]  # snow and wind, then wind
    chi = env.weather[0]
    assert kinds(chi.environment.badges) == ["wind", "snow"]
    assert (chi.favorite, chi.spread) == ("GB", 3.0)
    assert (env.by_total[0].favorite, env.by_total[0].spread) == ("KC", 2.5)
    assert env.forecast_at == NOW


def test_a_week_without_games_is_empty():
    env = MatchupData().week_environment(5)
    assert env.by_total == [] and env.weather == [] and env.forecast_at is None


# ---------- Loading from the database ----------

def games_rows():
    base = {"season": 2026, "game_type": "REG", "gameday": "2026-11-22", "gametime": None, "surface": None,
            "temp": None, "wind": None, "div_game": None, "espn_id": None, "away_score": None, "home_score": None}
    return [
        {**base, "game_id": "g1", "week": 11, "away_team": "BUF", "home_team": "KC", "roof": "outdoors",
         "spread_line": 2.5, "total_line": 51.5, "espn_id": "e-kc"},
        {**base, "game_id": "g2", "week": 11, "away_team": "MIN", "home_team": "DET", "roof": "dome",
         "spread_line": 6.5, "total_line": 49.0, "espn_id": "e-det"},
        {**base, "game_id": "g0", "week": 1, "away_team": "KC", "home_team": "LAC", "roof": "outdoors",
         "spread_line": 1.0, "total_line": 45.0, "espn_id": "e-week1", "away_score": 20, "home_score": 17},
    ]


def weather_row(event, wind, fetched_at, chance=0.0, week=11, away="BUF", home="KC"):
    return {"espn_event_id": event, "season": 2026, "week": week, "away_team": away, "home_team": home,
            "kickoff": "2026-11-22T18:00Z", "venue": "Arrowhead", "city": "Kansas City", "indoor": 0,
            "temperature_f": 40.0, "wind_mph": wind, "precip_probability": chance, "precipitation_in": 0.0,
            "fetched_at": fetched_at}


def test_forecasts_load_by_the_games_espn_id(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    db.upsert(conn, "games", games_rows())
    db.upsert(conn, "game_weather", [weather_row("e-kc", 17.0, "2026-11-20T00:00:00+00:00")])
    data = load_matchups(conn, 2026, ScoringFormat.PPR)
    assert data.forecast("KC", 11).wind_mph == 17.0 and data.forecast("BUF", 11).wind_mph == 17.0
    kc = data.environment("KC", 11)
    assert kc.total == 51.5 and kinds(kc.badges) == ["wind"] and kc.forecast_at == "2026-11-20T00:00:00+00:00"
    assert kinds(data.environment("DET", 11).badges) == ["dome"]  # from the schedule's roof
    assert data.environment("KC", 12) is None  # no game


def test_a_playoff_or_preseason_forecast_doesnt_land_on_a_regular_season_week(tmp_path):
    # ESPN numbers playoff and preseason weeks from 1 too: a KC playoff game is "week 1".
    conn = db.connect(tmp_path / "t.db")
    db.upsert(conn, "games", games_rows())
    db.upsert(conn, "game_weather", [weather_row("e-playoff", 30.0, "2027-01-12T00:00:00+00:00", chance=90,
                                                 week=1, away="HOU", home="KC")])
    data = load_matchups(conn, 2026, ScoringFormat.PPR)
    assert data.forecast("KC", 1) is None and data.forecast("HOU", 1) is None


def test_a_played_game_shows_no_forecast(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    db.upsert(conn, "games", games_rows())
    db.upsert(conn, "game_weather", [weather_row("e-week1", 30.0, "2026-09-07T00:00:00+00:00", chance=90,
                                                 week=1, away="KC", home="LAC")])
    data = load_matchups(conn, 2026, ScoringFormat.PPR)
    env = data.environment("KC", 1)
    assert env.badges == [] and env.forecast_at is None and env.total == 45.0
    assert data.week_environment(1).weather == []


def test_an_open_retractable_roof_is_outdoors_whatever_espn_says():
    assert kinds(badges(forecast(wind=20, indoor=True), "open")) == ["wind"]
    assert kinds(badges(forecast(wind=20, indoor=True), "outdoors")) == ["wind"]
    assert kinds(badges(forecast(wind=20, indoor=True), None)) == ["dome"]  # no roof known: ESPN decides


def test_a_database_without_weather_still_loads(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    db.upsert(conn, "games", games_rows())
    conn.execute("DROP TABLE game_weather")
    data = load_matchups(conn, 2026, ScoringFormat.PPR)
    assert data.forecasts == {} and data.environment("KC", 11).badges == []


# ---------- API ----------

client = TestClient(app)


@pytest.fixture
def served():
    data = week_data()
    app.dependency_overrides[get_matchups] = lambda: (data, {"season": 2026, "weeks": [1, 18]})
    yield data


def test_environment_endpoint(served):
    body = client.get("/start-sit/environment?week=11").json()
    assert body["week"] == 11
    assert [g["home"] for g in body["by_total"]] == ["KC", "DET", "CHI"]
    assert body["weather"][0]["environment"]["badges"][0] == {
        "kind": "wind", "label": "Wind 24 mph", "detail": "Winds of 15+ mph cut passing and kicking."}


def test_environment_endpoint_without_a_database():
    body = client.get("/start-sit/environment?week=3").json()
    assert body == {"week": 3, "by_total": [], "weather": [], "forecast_at": None}


def test_environment_endpoint_checks_the_week():
    assert client.get("/start-sit/environment?week=30").status_code == 422
