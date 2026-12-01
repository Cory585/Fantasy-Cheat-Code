"""Two to four players side by side: who's better going forward, not just this week.

Each row comes from what the rest of the site already computes, so the numbers match:
rest-of-season value (the trade analyzer's ValuationService), points per game and red-zone
work (the player's usage, app/services/usage.py), the remaining schedule (outlooks), and
tags (tags.player_tags, as /tags lists them).
"""

from statistics import mean

from app.models.compare import RECENT_GAMES, ComparedPlayer, PlayerComparison
from app.models.player import Player, PlayerOutlook
from app.models.tags import PlayerTag
from app.services.outlook import schedule_label
from app.services.tags import player_tags
from app.services.usage import UsageData
from app.services.valuation import ValuationService

# Rows where the best value is the highest; "schedule" is best at the lowest rank (easiest).
HIGHER_IS_BETTER = ("ros_projection", "ppg_season", "ppg_recent", "red_zone_touches")


def compare(players: list[Player], valuation: ValuationService, usage: UsageData,
            outlooks: dict[str, PlayerOutlook], stat_tags: dict[str, list[PlayerTag]],
            current_week: int | None) -> PlayerComparison:
    rows = [_row(p, valuation, usage, outlooks.get(p.id), stat_tags, current_week) for p in players]
    return PlayerComparison(players=rows, leaders=leaders(rows))


def _row(player: Player, valuation: ValuationService, usage: UsageData, outlook: PlayerOutlook | None,
         stat_tags: dict[str, list[PlayerTag]], current_week: int | None) -> ComparedPlayer:
    weekly = usage.usage(player)
    played = [w for w in weekly.weeks if w.status == "played"]
    points = [w.points for w in played if w.points is not None]
    red_zone = [(w.red_zone_targets or 0) + (w.red_zone_carries or 0) for w in played
                if w.red_zone_targets is not None or w.red_zone_carries is not None]
    rank = outlook.sos_rank if outlook else None
    teams = outlook.sos_teams if outlook else 0
    return ComparedPlayer(
        player=player,
        ros_projection=round(valuation.projection(player), 1),
        games=len(played),
        ppg_season=round(mean(points), 1) if points else None,
        ppg_recent=round(mean(points[-RECENT_GAMES:]), 1) if points else None,
        red_zone_touches=sum(red_zone) if red_zone else None,
        schedule_rank=rank,
        schedule_teams=teams,
        schedule_label=schedule_label(rank, teams) if rank else None,
        tags=player_tags(player, stat_tags, outlook, current_week),
        usage=weekly,
    )


def leaders(rows: list[ComparedPlayer]) -> dict[str, list[str]]:
    """Each row's best player ids (ties share it). A row where nobody has a value, or everyone
    ties, has no leader: there's nothing to point out."""
    out: dict[str, list[str]] = {}
    values = {key: {r.player.id: getattr(r, key) for r in rows} for key in HIGHER_IS_BETTER}
    values["schedule"] = {r.player.id: -r.schedule_rank for r in rows if r.schedule_rank is not None}
    for key, by_id in values.items():
        known = {pid: v for pid, v in by_id.items() if v is not None}
        if not known:
            continue
        best = max(known.values())
        top = [pid for pid, v in known.items() if v == best]
        if len(top) < len(rows):
            out[key] = top
    return out
