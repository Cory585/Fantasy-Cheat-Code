"""Game environment: weather, dome, and Vegas lines for each game, as badges people can read.

The forecasts come from Open-Meteo through `python -m app.data.collect --datasets weather`
(`game_weather`), the roof and lines from the nflverse schedule (`games.roof`, `total_line`,
`spread_line`). Projections already account for weather where a model uses it; this makes it
visible. Every threshold is here, and in the backend README.
"""

from dataclasses import dataclass
from typing import Protocol

from app.models.game_environment import GameBadge, GameEnvironment, WeekEnvironment, WeekGame

# Winds of this many mph or more cut passing and kicking.
WIND_MPH = 15
# A precipitation chance (percent) at or above this gets a Rain or Snow badge.
PRECIP_CHANCE = 50
# At or below this temperature (°F), likely precipitation is called snow.
SNOW_TEMP_F = 32
# nflverse `games.roof` values: indoors, and outdoors (a retractable roof left open counts as
# outdoors, whatever ESPN's per-venue "indoor" flag says).
INDOOR_ROOFS = frozenset({"dome", "closed"})
OUTDOOR_ROOFS = frozenset({"open", "outdoors"})


@dataclass(frozen=True)
class Forecast:
    """A game-time forecast, averaged over the three hours from kickoff (see weather.py)."""

    indoor: bool
    temperature_f: float | None
    wind_mph: float | None
    precip_probability: float | None
    fetched_at: str  # ISO 8601, UTC


def badges(forecast: Forecast | None, roof: str | None = None) -> list[GameBadge]:
    """What's worth flagging about a game's conditions. Indoors, only "Dome": the weather outside
    doesn't matter. Outdoors, only what passes a threshold; nothing without a forecast."""
    roof = (roof or "").lower()
    indoors = roof in INDOOR_ROOFS or (roof not in OUTDOOR_ROOFS and forecast is not None and forecast.indoor)
    if indoors:
        return [GameBadge(kind="dome", label="Dome", detail="Played indoors, so weather doesn't affect it.")]
    if forecast is None:
        return []
    out = []
    if forecast.wind_mph is not None and forecast.wind_mph >= WIND_MPH:
        out.append(GameBadge(kind="wind", label=f"Wind {forecast.wind_mph:.0f} mph",
                             detail=f"Winds of {WIND_MPH}+ mph cut passing and kicking."))
    chance = forecast.precip_probability
    if chance is not None and chance >= PRECIP_CHANCE:
        cold = forecast.temperature_f is not None and forecast.temperature_f <= SNOW_TEMP_F
        if cold:
            out.append(GameBadge(kind="snow", label=f"Snow {chance:.0f}%",
                                 detail=f"{chance:.0f}% chance of precipitation at {forecast.temperature_f:.0f}°F: "
                                        "snow slows passing and kicking."))
        else:
            out.append(GameBadge(kind="rain", label=f"Rain {chance:.0f}%",
                                 detail=f"{chance:.0f}% chance of rain: wet balls mean more fumbles and fewer deep "
                                        "passes."))
    return out


def environment(forecast: Forecast | None, roof: str | None, total: float | None) -> GameEnvironment:
    """A game's badges, Vegas total, and when its forecast was made."""
    shown = badges(forecast, roof)
    indoor = any(b.kind == "dome" for b in shown)
    return GameEnvironment(
        total=total,
        badges=shown,
        # Indoors the forecast doesn't matter, so there's no "forecast as of" to show.
        forecast_at=forecast.fetched_at if forecast is not None and not indoor else None,
    )


def is_bad_weather(env: GameEnvironment) -> bool:
    """Whether any badge is weather (wind, rain, or snow), not just a dome."""
    return any(b.kind != "dome" for b in env.badges)


class ScheduledGame(Protocol):
    """What week_games reads from a game (app.services.matchups.Game)."""

    opponent: str
    gameday: str | None
    total: float | None
    favored_by: float | None
    roof: str | None


def week_games(week: int, games: list[tuple[str, ScheduledGame, Forecast | None]]) -> WeekEnvironment:
    """The week's games, each once as (home team, game, forecast), by Vegas total (highest
    first) and by weather (worst first). MatchupData.week_environment gathers them."""
    rows: list[tuple[WeekGame, float]] = []  # with how bad the weather is
    for team, game, forecast in games:
        env = environment(forecast, game.roof, game.total)
        favorite = spread = None
        if game.favored_by:  # positive: the home team is favored
            favorite = team if game.favored_by > 0 else game.opponent
            spread = abs(game.favored_by)
        row = WeekGame(away=game.opponent, home=team, gameday=game.gameday, total=game.total,
                       favorite=favorite, spread=spread, environment=env)
        rows.append((row, severity(env, forecast)))
    by_total = sorted((g for g, _ in rows if g.total is not None), key=lambda g: (-g.total, g.home))
    weather = [g for g, _ in sorted(rows, key=lambda pair: (-pair[1], pair[0].home)) if is_bad_weather(g.environment)]
    stamps = [g.environment.forecast_at for g, _ in rows if g.environment.forecast_at]
    return WeekEnvironment(week=week, by_total=by_total, weather=weather, forecast_at=max(stamps, default=None))


def severity(env: GameEnvironment, forecast: Forecast | None) -> float:
    """How much a game's weather should worry anyone, to order the worst first: each weather
    badge counts (snow double), then the wind breaks ties. 0 indoors or without a forecast."""
    kinds = [b.kind for b in env.badges if b.kind != "dome"]
    if not kinds or forecast is None:
        return 0.0
    return 100 * (len(kinds) + kinds.count("snow")) + (forecast.wind_mph or 0)
