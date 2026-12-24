"""The chance a waiver claim goes through, from an imported league's waiver order.

In a waiver-order league, the team highest in the order that claims a player gets him. So your
claim goes through if none of the teams ahead of you claims the same player. Nobody can see
their claims, so this is an estimate, from two things that can be seen:

- **Demand**: how widely the player is rostered in ESPN leagues, plus how fast he's being added
  (`ADDS_WEIGHT` per point gained today). Kickers and defenses count `STREAMER_DISCOUNT` of
  that: people swap them weekly without spending a claim. Without collected rates, the order of
  the pickup list stands in.
- **Need**: what he'd add to that team's own best lineup, as a share of his projection (at most
  `MAX_NEED`, so an empty kicker spot doesn't put kickers ahead of everyone).

Each team ahead spends its one claim on one of its favorites by demand x (1 + need): the first
with chance `FIRST_CHOICE`, the next with `NEXT_CHOICE` of that, and so on for `TARGETS`
players. What's left over (about 1 in 7) is a team that doesn't claim anyone. The chance your
claim goes through is the chance every team ahead went elsewhere.

The weights are judgments, not fitted to past claims: no provider publishes those. The answer
is best read as likely, even, or unlikely, so it's rounded to `ROUND_TO`.
"""

import math
from collections.abc import Callable, Sequence

from app.data.ownership import OwnershipTable
from app.models.league_import import LeagueMate
from app.models.player import Player, Position
from app.models.waivers import ClaimOdds, WaiverCandidate

ADDS_WEIGHT = 5.0
STREAMER_DISCOUNT = 0.5
MAX_NEED = 0.5
FIRST_CHOICE = 0.35
NEXT_CHOICE = 0.6
TARGETS = 8  # players a team might claim
RIVAL_TARGETS = 3  # a team is named as a rival for its first few choices only
MAX_RIVALS = 3  # teams named per player
POOL = 60  # the most in-demand players each team chooses among
ROUND_TO = 0.05
MAX_CHANCE = 0.95  # with any team ahead, a claim is never certain


def teams_ahead(mates: Sequence[LeagueMate]) -> list[LeagueMate] | None:
    """The teams that claim before yours, first claim first. None without a waiver order (a
    FAAB league, or a provider that didn't send your place)."""
    mine = next((m for m in mates if m.mine), None)
    if mine is None or mine.waiver_position is None:
        return None
    ahead = [m for m in mates if not m.mine and m.waiver_position is not None
             and m.waiver_position < mine.waiver_position]
    return sorted(ahead, key=lambda m: m.waiver_position)


def demand(available: Sequence[WaiverCandidate], ownership: OwnershipTable) -> dict[str, float]:
    """How much people in general want each available player, by player id (0 or more)."""
    def wanted(place: int, player: Player) -> float:
        if ownership:
            owned = ownership.get(player)
            base = owned.percent + ADDS_WEIGHT * max(owned.change, 0.0) if owned else 0.0
        else:
            base = float(len(available) - place)
        return base * (STREAMER_DISCOUNT if player.position in (Position.K, Position.DST) else 1.0)

    return {c.player.id: wanted(place, c.player) for place, c in enumerate(available)}


def claim_odds(ahead: Sequence[LeagueMate], available: Sequence[WaiverCandidate], ownership: OwnershipTable,
               need: Callable[[LeagueMate, WaiverCandidate], float]) -> dict[str, ClaimOdds]:
    """The odds for each player some team ahead might claim, by player id; for anyone else,
    see `unwanted`. `available` is every position's pickups, best first; `need` is the points a
    player would add to a team's best lineup."""
    wants = demand(available, ownership)
    pool = sorted(available, key=lambda c: wants[c.player.id], reverse=True)[:POOL]
    missed: dict[str, float] = {}  # chance that nobody ahead claims him
    rivals: dict[str, list[tuple[int, str]]] = {}
    for team in ahead:
        appeal = {}
        for candidate in pool:
            # An empty roster says nothing about what a team needs: it wants what everyone wants.
            share = need(team, candidate) / candidate.projection if team.roster else 0.0
            appeal[candidate.player.id] = wants[candidate.player.id] * (1 + min(max(share, 0.0), MAX_NEED))
        for choice, player_id in enumerate(sorted(appeal, key=appeal.__getitem__, reverse=True)[:TARGETS]):
            missed[player_id] = missed.get(player_id, 1.0) * (1 - FIRST_CHOICE * NEXT_CHOICE**choice)
            if choice < RIVAL_TARGETS:
                rivals.setdefault(player_id, []).append((choice, team.name))
    return {
        player_id: ClaimOdds(
            chance=min(_round(chance), MAX_CHANCE), teams_ahead=len(ahead),
            rivals=[name for _, name in sorted(rivals.get(player_id, []), key=lambda r: r[0])[:MAX_RIVALS]])
        for player_id, chance in missed.items()
    }


def unwanted(ahead: Sequence[LeagueMate]) -> ClaimOdds:
    """The odds for a player no team ahead is expected to claim: certain only with first claim."""
    return ClaimOdds(chance=MAX_CHANCE if ahead else 1.0, teams_ahead=len(ahead))


def _round(chance: float) -> float:
    return round(max(ROUND_TO, math.floor(chance / ROUND_TO + 0.5) * ROUND_TO), 2)
