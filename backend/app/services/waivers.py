"""Waiver wire: who to pick up, and who to drop for them.

Candidates are players on none of the profile's league rosters. Each gets a **pickup score**:

- **Rest of season** (`horizon=ros`): projected points (schedule- and form-adjusted, as in trade
  values) minus a replacement-level player at the position for the league size: the same value
  over replacement the trade analyzer uses, but not floored at 0, since most of the waiver wire
  sits below the line and the order there still matters.
- **This week** (`horizon=week`): start/sit's expected points for the week (injuries, byes,
  matchup, and the K/DST models included) minus a replacement level for the week: the same
  lineup fill as rest of season, over the providers' projections for that week. Without it,
  streaming QBs, kickers, and defenses would bury every RB, WR, and TE in the all-positions list.

Then **bonuses** for signs of a growing role that projections are slow to catch, in points per
game (BONUSES), counted for up to BONUS_GAMES of the games left (rest of season) or once (week):

- an **opening**: a teammate at the same position who outscored the player this season is Out
  or on IR on the latest injury report (never for a player who is out himself);
- **Snaps rising** and **Trending adds** tags, and a **Hot streak**.

Pickups are split into **tiers** where the score drops sharply, as on the tier page. With an
imported league that has a waiver order, each also has the chance a claim for him goes through
(see waiver_claims.py).

The **drop** for a league is its bench player (not in the best lineup by rest-of-season
projection) with the least rest-of-season value whose loss still leaves a full lineup in every
remaining week, so a backup covering a bye is kept. A player listed Out sits out this week only;
one on IR, every week.
"""

import statistics
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field

from app.data.ownership import OwnershipTable
from app.models.injuries import InjuryEntry
from app.models.league_import import LeagueMate
from app.models.player import Player, PlayerOutlook, Position
from app.models.start_sit import SLOT_POSITIONS, Effect, GameStatus, LineupSlot, Reason
from app.models.tags import PlayerTag
from app.models.trade import LeagueSettings
from app.models.waivers import ClaimOdds, DropSuggestion, WaiverCandidate
from app.services.outlook import schedule_label
from app.services.start_sit import FILL_ORDER, StartSitAdvisor
from app.services.tiers import group_into_tiers
from app.services.valuation import ValuationService, fill_lineups
from app.services.waiver_claims import claim_odds, unwanted

# Points per game each sign of a growing role adds to the pickup score.
BONUSES = {"opening": 2.0, "snaps_rising": 1.5, "trending_adds": 1.0, "hot": 0.75}
BONUS_GAMES = 4  # rest of season: a bonus counts for at most this many games (roles settle)
OPENING_STATUSES = {"Out", "Injured reserve"}
OPENING_MIN_PPG = 6.0  # an injured teammate scoring less than this leaves no real opening
POOL_SIZE = 200  # the best unrostered players by projection that get scored
MAX_CANDIDATES = 50
POSITIONS = (Position.QB, Position.RB, Position.WR, Position.TE, Position.K, Position.DST)


@dataclass(frozen=True)
class Opening:
    teammate: Player
    status: str
    injury: str | None


@dataclass
class WaiverService:
    players: list[Player]
    valuation: ValuationService
    advisor: StartSitAdvisor
    tags: Callable[[Player], list[PlayerTag]]  # a player's tags (stat-based and status)
    outlooks: dict[str, PlayerOutlook]
    injuries: list[InjuryEntry]  # the latest injury report
    ownership: OwnershipTable = field(default_factory=OwnershipTable)  # how widely players are rostered

    # ---------- pickups ----------

    def candidates(self, rostered: set[str], league: LeagueSettings, horizon: str = "ros",
                   position: Position | None = None, limit: int = MAX_CANDIDATES,
                   ahead: Sequence[LeagueMate] | None = None) -> list[WaiverCandidate]:
        """The best pickups among players on no roster in `rostered`, best first. `ahead`: the
        teams that claim before yours, for each pickup's claim odds (None: no waiver order)."""
        week = self.advisor.current_week
        scored, basis = self._score(rostered, league, horizon, position)
        # Tiers come from the whole list, so asking for fewer players doesn't move them.
        for number, tier in enumerate(group_into_tiers(scored[:MAX_CANDIDATES], lambda c: c.score), start=1):
            for candidate in tier:
                candidate.tier = number
        odds: dict[str, ClaimOdds] = {}
        if ahead is not None:
            # Other teams choose from every position, whichever one is being looked at.
            everyone = scored if position is None else self._score(rostered, league, horizon, None)[0]
            odds = claim_odds(ahead, everyone, self.ownership, self._need(ahead, league, horizon, week))
        best = scored[:limit]
        for i, candidate in enumerate(best):
            # Reasons are the costly part of a candidate: only the ones returned get them.
            candidate.rank = i + 1
            player, projection, over, tags, opening, signs = basis[candidate.player.id]
            candidate.reasons = self._reasons(player, horizon, week, projection, over, tags, signs, opening, league)
            if ahead is not None:
                candidate.claim = odds.get(player.id) or unwanted(ahead)
        return best

    def _score(self, rostered: set[str], league: LeagueSettings, horizon: str, position: Position | None):
        """Every scored pickup, best first, and what each one's reasons are made from."""
        pool = [p for p in self.players
                if p.id not in rostered and p.position in POSITIONS and (position is None or p.position == position)]
        pool.sort(key=self.valuation.projection, reverse=True)
        openings = self._openings()
        week = self.advisor.current_week
        week_levels = self._week_levels(league, week) if horizon == "week" else {}
        scored: list[WaiverCandidate] = []
        basis: dict[str, tuple[Player, float, float, list[PlayerTag], Opening | None, list[str]]] = {}
        for player in pool[:POOL_SIZE]:
            if horizon == "week":
                outlook = self.advisor.evaluate(player, week)
                if outlook.status != GameStatus.UPCOMING:
                    continue  # on bye, or the game is over: nothing to pick up for this week
                projection, games = outlook.projection, 1
                over = projection - week_levels.get(player.position, 0.0)
            else:
                projection = self.valuation.projection(player)
                over = projection - self.valuation.replacement_level(player.position, league)
                games = min(self._games_left(player), BONUS_GAMES)
            if projection <= 0:
                continue
            opening = openings.get(player.id)
            tags = self.tags(player)
            signs = self._signs(tags, opening)
            bonus = sum(BONUSES[key] for key in signs) * games
            scored.append(WaiverCandidate(
                player=player, rank=0, score=round(over + bonus, 2), projection=round(projection, 2),
                over_replacement=round(over, 2), bonus=round(bonus, 2),
                opening=opening.teammate.name if opening else None, reasons=[]))
            basis[player.id] = (player, projection, over, tags, opening, signs)
        scored.sort(key=lambda c: (c.score, c.projection), reverse=True)
        return scored, basis

    def _need(self, teams: Sequence[LeagueMate], league: LeagueSettings, horizon: str,
              week: int) -> Callable[[LeagueMate, WaiverCandidate], float]:
        """How many points a pickup would add to a team's best lineup, for the horizon."""
        by_id = {p.id: p for p in self.players}
        slots = {LineupSlot(slot): count for slot, count in league.roster_slots.items()}

        def points(player: Player) -> float:
            if horizon == "week":
                return player.week_projection(week) or 0.0
            return self.valuation.projection(player)

        def total(values: dict[str, float], players: Sequence[Player]) -> float:
            return sum(values[pid] for pid in _best_lineup(players, slots, lambda p: values[p.id]))

        rosters = {}
        for team in teams:
            players = [by_id[pid] for pid in team.roster if pid in by_id]
            values = {p.id: points(p) for p in players}
            rosters[team.id] = (players, values, total(values, players))

        def need(team: LeagueMate, candidate: WaiverCandidate) -> float:
            players, values, before = rosters[team.id]
            player = candidate.player
            return total({**values, player.id: candidate.projection}, [*players, player]) - before

        return need

    def _week_levels(self, league: LeagueSettings, week: int) -> dict[Position, float]:
        """Each position's replacement level for one week: the best weekly projection left
        after every team's lineup is filled (as `fill_lineups` does for rest of season)."""
        pools = {pos: sorted((p.week_projection(week) or 0.0 for p in self.players if p.position == pos), reverse=True)
                 for pos in Position}
        levels, _ = fill_lineups(pools, league)
        return levels

    def _signs(self, tags: list[PlayerTag], opening: Opening | None) -> list[str]:
        keys = {t.key for t in tags}
        signs = [key for key in ("snaps_rising", "trending_adds", "hot") if key in keys]
        return (["opening"] if opening else []) + signs

    def _reasons(self, player: Player, horizon: str, week: int, projection: float, over: float,
                 tags: list[PlayerTag], signs: list[str], opening: Opening | None,
                 league: LeagueSettings) -> list[Reason]:
        pos = player.position.value
        reasons = []
        line = f"a replacement-level {pos} in a {league.num_teams}-team league"
        if horizon == "ros":
            text = (f"Projects {projection:.0f} points the rest of the season, "
                    f"{abs(over):.0f} {'more' if over >= 0 else 'fewer'} than {line}.")
        else:
            text = (f"Expected {projection:.1f} points in week {week}, "
                    f"{abs(over):.1f} {'more' if over >= 0 else 'fewer'} than {line}.")
        reasons.append(Reason(kind="projection", text=text, effect=Effect.PLUS if over > 0 else Effect.NEUTRAL))
        if opening:
            injury = f" ({opening.injury.lower()})" if opening.injury else ""
            reasons.append(Reason(kind="opening", effect=Effect.PLUS,
                                  text=f"Opening: {opening.teammate.name} is {opening.status.lower()}{injury}."))
        details = {t.key: t.detail for t in tags}
        labels = {"snaps_rising": "Snaps rising", "trending_adds": "Trending adds", "hot": "Hot streak"}
        for key in signs:
            if key in labels:
                detail = f": {details[key]}" if details.get(key) else ""
                reasons.append(Reason(kind=key, effect=Effect.PLUS, text=f"{labels[key]}{detail}."))
        outlook = self.outlooks.get(player.id)
        if horizon == "ros" and outlook:
            label = schedule_label(outlook.sos_rank, outlook.sos_teams)
            if label in ("easy", "hard"):
                reasons.append(Reason(kind="schedule", effect=Effect.PLUS if label == "easy" else Effect.MINUS,
                                      text=f"{'Easy' if label == 'easy' else 'Tough'} schedule ahead for {pos}s "
                                           f"({outlook.sos_rank} of {outlook.sos_teams})."))
        if player.injury_status:
            reasons.append(Reason(kind="injury", effect=Effect.MINUS, text=f"Listed {player.injury_status}."))
        return reasons

    def _openings(self) -> dict[str, Opening]:
        """Player id -> the injured teammate whose work they could take: the best-scoring
        teammate at the same position who is Out or on IR, if they outscored the player."""
        by_id = {p.id: p for p in self.players}
        injured: dict[tuple[str, Position], list[Opening]] = defaultdict(list)
        for entry in self.injuries:
            teammate = by_id.get(entry.player_id)
            if teammate and entry.status in OPENING_STATUSES and teammate.position in POSITIONS:
                injured[(teammate.team, teammate.position)].append(Opening(teammate, entry.status, entry.injury))
        out = {o.teammate.id for options in injured.values() for o in options}
        result = {}
        for player in self.players:
            options = injured.get((player.team, player.position))
            if not options or player.id in out or player.injury_status in ("O", "IR"):
                continue  # nobody hurt beside him, or he's out himself
            mine = self._ppg(player)
            best = max(options, key=lambda o: self._ppg(o.teammate))
            theirs = self._ppg(best.teammate)
            if theirs >= OPENING_MIN_PPG and theirs > mine:
                result[player.id] = best
        return result

    def _ppg(self, player: Player) -> float:
        history = self.advisor.matchups.history_for(player)
        return statistics.fmean(history.values()) if history else 0.0

    def _games_left(self, player: Player) -> int:
        return sum(1 for week in self._weeks() if not self._on_bye(player, week))

    # ---------- drop ----------

    def drop(self, roster: Sequence[Player], slots: dict[LineupSlot, int]) -> DropSuggestion | None:
        """The bench player with the least rest-of-season value that the lineup doesn't need in
        any remaining week (None when every bench player covers a bye, or there's no bench)."""
        players = list({p.id: p for p in roster}.values())
        starters = _best_lineup(players, slots, self.valuation.projection)
        bench = sorted((p for p in players if p.id not in starters), key=self.valuation.projection)
        weeks = self._weeks()
        full = {week: self._fillable(players, slots, week) for week in weeks}
        for player in bench:
            rest = [p for p in players if p.id != player.id]
            needed = [w for w in weeks if self._fillable(rest, slots, w) < full[w]]
            if needed:
                continue
            projection = self.valuation.projection(player)
            return DropSuggestion(
                player=player, projection=round(projection, 2),
                reason=(f"Your bench player with the least rest-of-season value ({projection:.0f} points), "
                        f"and you can field a full lineup every remaining week without him."))
        return None

    def _weeks(self) -> range:
        return range(self.advisor.current_week, self.advisor.weeks[1] + 1)

    def _on_bye(self, player: Player, week: int) -> bool:
        matchups = self.advisor.matchups
        if matchups.has_schedule(player.team):
            return matchups.game(player.team, week) is None
        return player.bye_week == week

    def _fillable(self, players: Iterable[Player], slots: dict[LineupSlot, int], week: int) -> int:
        """How many lineup spots the players can fill in a week. Byes sit out; so do players on
        IR, every week, and players listed Out, this week only (they're usually back soon)."""
        def sits(p: Player) -> bool:
            return p.injury_status == "IR" or (p.injury_status == "O" and week == self.advisor.current_week)

        available = [p for p in players if not self._on_bye(p, week) and not sits(p)]
        return len(_best_lineup(available, slots, lambda p: 0.0))


def _best_lineup(players: Sequence[Player], slots: dict[LineupSlot, int], value) -> set[str]:
    """Ids of the players who start: narrowest spots first, each with the best player left who
    fits (the same fill as start/sit's lineup, which is optimal because wider spots take
    everything narrower ones do)."""
    left = sorted(players, key=value, reverse=True)
    chosen = set()
    for slot in FILL_ORDER:
        for _ in range(slots.get(slot, 0)):
            pick = next((p for p in left if p.position in SLOT_POSITIONS[slot]), None)
            if pick is None:
                break
            left.remove(pick)
            chosen.add(pick.id)
    return chosen
