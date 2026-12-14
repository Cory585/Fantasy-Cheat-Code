"""Import a league from Sleeper or ESPN: read it, put it in one shape, and match its players to ours.

Each provider's league becomes a `SourceLeague`: name, our lineup slots, scoring, playoff
weeks, and every team with its players and waiver position. Players are matched to our pool
by id (Sleeper's ids are ours; a Sleeper defense's id is its team) or by `Player.espn_id`
(ESPN), and a defense the ids miss by its team. Players still unmatched are reported, never
silently dropped.

Lineup slots map to ours where they fit: ESPN's RB/WR and WR/TE spots and Sleeper's
two-position flexes become FLEX; OP and SUPER_FLEX become SUPERFLEX. Spots we don't have
(IDP, bench, IR, taxi) are left out.
"""

import math
from collections.abc import Iterable

import httpx

from app.config import REGULAR_SEASON_END_WEEK
from app.data.sources.espn_draft import EspnCredentials, LeagueNotFound, LeaguePrivate
from app.data.sources.espn_league import EspnLeagueSource
from app.data.sources.sleeper import SleeperSource
from app.models.league import DEFAULT_SLOTS, MAX_NAME, MAX_PLAYOFF_WEEKS, UnmatchedPlayer
from app.models.league_import import (
    ImportSource,
    SleeperLeagueChoice,
    SleeperLeagues,
    SourceLeague,
    SourcePlayer,
    SourceTeam,
)
from app.models.player import Player, Position
from app.models.start_sit import MAX_ROSTER, MAX_SLOT_COUNT
from app.models.trade import ScoringFormat

ESPN_SLOTS = {0: "QB", 2: "RB", 4: "WR", 6: "TE", 16: "DST", 17: "K", 23: "FLEX", 3: "FLEX", 5: "FLEX",
              7: "SUPERFLEX"}
ESPN_POSITIONS = {1: "QB", 2: "RB", 3: "WR", 4: "TE", 5: "K", 16: "DST"}
# ESPN proTeamId -> team abbreviation (Sleeper style). Used to name a player's team, and to
# match a defense, whose ESPN id (-16000 - proTeamId) our pool doesn't carry.
ESPN_TEAMS = {
    1: "ATL", 2: "BUF", 3: "CHI", 4: "CIN", 5: "CLE", 6: "DAL", 7: "DEN", 8: "DET", 9: "GB", 10: "TEN",
    11: "IND", 12: "KC", 13: "LV", 14: "LAR", 15: "MIA", 16: "MIN", 17: "NE", 18: "NO", 19: "NYG", 20: "NYJ",
    21: "PHI", 22: "ARI", 23: "PIT", 24: "LAC", 25: "SF", 26: "SEA", 27: "TB", 28: "WAS", 29: "CAR", 30: "JAX",
    33: "BAL", 34: "HOU",
}
ESPN_STAT_RECEPTIONS = 53

SLEEPER_SLOTS = {"QB": "QB", "RB": "RB", "WR": "WR", "TE": "TE", "K": "K", "DEF": "DST", "FLEX": "FLEX",
                 "WRRB_FLEX": "FLEX", "REC_FLEX": "FLEX", "WRRB_WRT": "FLEX", "SUPER_FLEX": "SUPERFLEX"}
SLEEPER_FAAB = 2  # settings.waiver_type: 2 is a FAAB budget, so there's no waiver order


class ImportNotFound(Exception):
    """The provider has no such league (or user)."""


class ImportPrivate(Exception):
    """ESPN refused: the league is private and the cookies are missing or wrong."""


class ImportUnavailable(Exception):
    """The provider couldn't be read, or answered with something we don't understand."""


# ---------- Shared ----------


def _slots(counts: Iterable[tuple[str, int]]) -> dict[str, int]:
    slots = dict.fromkeys(DEFAULT_SLOTS, 0)
    for slot, n in counts:
        slots[slot] = min(slots[slot] + n, MAX_SLOT_COUNT)
    return slots


def _scoring(points_per_reception: float | None) -> ScoringFormat | None:
    if points_per_reception is None:
        return None
    if points_per_reception >= 0.75:
        return ScoringFormat.PPR
    return ScoringFormat.HALF_PPR if points_per_reception >= 0.25 else ScoringFormat.STANDARD


def _playoffs(start: int | None, weeks: int) -> tuple[int, int] | None:
    """The playoff weeks if they fit a league's settings (at most MAX_PLAYOFF_WEEKS, in the
    season); otherwise None, and the league keeps its own."""
    if not isinstance(start, int) or weeks < 1:
        return None
    end = start + weeks - 1
    if start < 1 or end > REGULAR_SEASON_END_WEEK or weeks > MAX_PLAYOFF_WEEKS:
        return None
    return (start, end)


def _rounds(playoff_teams: int | None) -> int:
    return max(1, math.ceil(math.log2(playoff_teams))) if isinstance(playoff_teams, int) and playoff_teams > 1 else 1


def _name(text: object, fallback: str) -> str:
    name = " ".join(str(text or "").split())[:60]
    return name or fallback


# ---------- Sleeper ----------


def parse_sleeper(league: dict, rosters: list[dict], users: list[dict]) -> SourceLeague:
    """A Sleeper league from /league/{id}, its /rosters, and its /users. Raises ImportNotFound
    for a league in another sport (Sleeper's ids are shared across sports)."""
    if league.get("sport", "nfl") != "nfl":
        raise ImportNotFound(str(league.get("league_id")))
    settings = league.get("settings") or {}
    scoring = league.get("scoring_settings") or {}
    # A league that scores receptions at 0 may leave `rec` out entirely: that's standard.
    rec = scoring.get("rec", 0.0 if scoring else None)
    round_type = settings.get("playoff_round_type") or 0  # 1: two-week final; 2: two weeks a round
    rounds = _rounds(settings.get("playoff_teams"))
    weeks = rounds * 2 if round_type == 2 else rounds + (1 if round_type == 1 else 0)
    faab = settings.get("waiver_type") == SLEEPER_FAAB
    names = {u.get("user_id"): u for u in users if isinstance(u, dict)}
    teams = []
    for roster in rosters:
        if not isinstance(roster, dict) or roster.get("roster_id") is None:
            continue
        user = names.get(roster.get("owner_id")) or {}
        owner = user.get("display_name")
        team_name = (user.get("metadata") or {}).get("team_name") or owner
        players = []
        for pid in dict.fromkeys(str(p) for p in roster.get("players") or [] if p):
            is_defense = pid.isalpha() and pid.isupper()  # a defense's id is its team, e.g. "PIT"
            players.append(SourcePlayer(provider_id=pid, position="DST" if is_defense else None,
                                        team=pid if is_defense else None))
        position = (roster.get("settings") or {}).get("waiver_position")
        teams.append(SourceTeam(
            id=str(roster["roster_id"]), name=_name(team_name, f"Team {roster['roster_id']}"),
            owner=_name(owner, "") or None, players=players,
            waiver_position=None if faab or not isinstance(position, int) else position))
    teams.sort(key=lambda t: int(t.id))
    return SourceLeague(
        provider="sleeper", league_id=str(league.get("league_id")), season=int(league.get("season")),
        name=_name(league.get("name"), "Sleeper league"),
        slots=_slots((SLEEPER_SLOTS[p], 1) for p in league.get("roster_positions") or [] if p in SLEEPER_SLOTS),
        scoring=_scoring(float(rec) if isinstance(rec, int | float) else None),
        playoff_weeks=_playoffs(settings.get("playoff_week_start"), weeks), teams=teams)


# ---------- ESPN ----------


def _espn_team_name(team: dict) -> str:
    name = team.get("name") or " ".join(p for p in (team.get("location"), team.get("nickname")) if p)
    return _name(name, f"Team {team.get('id')}")


def _espn_playoffs(schedule: dict) -> tuple[int, int] | None:
    """The NFL weeks of an ESPN league's playoffs. `matchupPeriods` maps each matchup period to
    its weeks (scoring periods), so multi-week matchups and late starts come out right; without
    it, a matchup period is taken to be one week from week 1."""
    regular = schedule.get("matchupPeriodCount")
    if not isinstance(regular, int):
        return None
    length = schedule.get("playoffMatchupPeriodLength")
    rounds = _rounds(schedule.get("playoffTeamCount"))
    periods = schedule.get("matchupPeriods")
    if isinstance(periods, dict) and periods:
        weeks = [w for period in range(regular + 1, regular + rounds + 1)
                 for w in periods.get(str(period)) or [] if isinstance(w, int)]
        return _playoffs(min(weeks), max(weeks) - min(weeks) + 1) if weeks else None
    return _playoffs(regular + 1, rounds * (length if isinstance(length, int) and length > 0 else 1))


def parse_espn(data: dict, league_id: str, season: int) -> SourceLeague:
    """An ESPN league from its JSON (views mRoster, mTeam, mSettings)."""
    settings = data.get("settings") or {}
    counts = (settings.get("rosterSettings") or {}).get("lineupSlotCounts") or {}
    slots = _slots((ESPN_SLOTS[int(slot)], n) for slot, n in counts.items()
                   if str(slot).isdigit() and int(slot) in ESPN_SLOTS and isinstance(n, int) and n > 0)
    items = (settings.get("scoringSettings") or {}).get("scoringItems") or []
    # ESPN leaves receptions out of the scoring items when they score 0: that's standard.
    rec = next((i.get("points") for i in items if isinstance(i, dict) and i.get("statId") == ESPN_STAT_RECEPTIONS),
               0.0 if items else None)
    playoffs = _espn_playoffs(settings.get("scheduleSettings") or {})
    # A FAAB league has a budget instead of a waiver order, though ESPN still sends a rank.
    faab = bool((settings.get("acquisitionSettings") or {}).get("isUsingAcquisitionBudget"))
    members = {m.get("id"): m for m in data.get("members") or [] if isinstance(m, dict)}
    teams = []
    for team in data.get("teams") or []:
        if not isinstance(team, dict) or not isinstance(team.get("id"), int):
            continue
        owner_ids = team.get("owners") or []
        member = members.get(owner_ids[0]) if owner_ids else None
        owner = (member or {}).get("displayName")
        players = []
        for entry in (team.get("roster") or {}).get("entries") or []:
            pid = entry.get("playerId")
            if not isinstance(pid, int):
                continue
            info = (entry.get("playerPoolEntry") or {}).get("player") or {}
            players.append(SourcePlayer(
                provider_id=str(pid), espn_id=pid, name=_name(info.get("fullName"), "") or None,
                position=ESPN_POSITIONS.get(info.get("defaultPositionId")),
                team=ESPN_TEAMS.get(info.get("proTeamId"))))
        rank = team.get("waiverRank")
        waiver = rank if isinstance(rank, int) and rank > 0 and not faab else None
        teams.append(SourceTeam(id=str(team["id"]), name=_espn_team_name(team), owner=_name(owner, "") or None,
                                players=players, waiver_position=waiver))
    teams.sort(key=lambda t: int(t.id))
    return SourceLeague(
        provider="espn", league_id=league_id, season=int(data.get("seasonId") or season),
        name=_name(settings.get("name"), "ESPN league"), slots=slots,
        scoring=_scoring(float(rec) if isinstance(rec, int | float) else None), playoff_weeks=playoffs, teams=teams)


# ---------- Matching ----------


class PlayerIndex:
    """Our player pool keyed the ways providers name players. Built once per import, then used
    for every team in the league."""

    def __init__(self, players: Iterable[Player]):
        players = list(players)
        self._by_id = {p.id: p for p in players}
        self._by_espn = {p.espn_id: p for p in players if p.espn_id is not None}
        self._defenses = {p.team: p for p in players if p.position == Position.DST and p.team}

    def match(self, team: SourceTeam) -> tuple[list[str], list[UnmatchedPlayer]]:
        """Our ids for the team's players, and the players left off: those we don't have, and any
        past MAX_ROSTER (`reason="roster_full"`)."""
        ids: list[str] = []
        seen: set[str] = set()
        unmatched = []
        full = []
        for source in team.players:
            if source.espn_id is not None:
                player = self._by_espn.get(source.espn_id)
            else:
                player = self._by_id.get(source.provider_id)
            if player is None and source.position == "DST" and source.team:
                player = self._defenses.get(source.team)
            if player is None:
                unmatched.append(UnmatchedPlayer(provider_id=source.provider_id, name=source.name,
                                                 position=source.position, team=source.team))
            elif player.id not in seen:
                if len(ids) < MAX_ROSTER:
                    ids.append(player.id)
                    seen.add(player.id)
                else:
                    full.append(UnmatchedPlayer(provider_id=source.provider_id, name=player.name,
                                                position=player.position.value, team=player.team,
                                                reason="roster_full"))
        return ids, unmatched + full


def match_players(team: SourceTeam, players: Iterable[Player] | PlayerIndex) -> tuple[list[str], list[UnmatchedPlayer]]:
    """`PlayerIndex.match` for one team; pass a `PlayerIndex` when matching several."""
    return (players if isinstance(players, PlayerIndex) else PlayerIndex(players)).match(team)


def league_name(source: SourceLeague) -> str:
    return source.name[:MAX_NAME].strip() or "Imported league"


# ---------- Reading the providers ----------


class LeagueImporter:
    def __init__(self, sleeper: SleeperSource, espn: EspnLeagueSource):
        self._sleeper = sleeper
        self._espn = espn

    def read(self, source: ImportSource, season: int) -> SourceLeague:
        """The league. `season` is the ESPN season (Sleeper league ids name their own)."""
        try:
            if source.provider == "sleeper":
                league = self._sleeper.league(source.league_id)
                if not isinstance(league, dict):
                    raise ImportNotFound(source.league_id)
                rosters = self._sleeper.league_rosters(source.league_id)
                users = self._sleeper.league_users(source.league_id)
                return parse_sleeper(league, rosters, users)
            credentials = (EspnCredentials(espn_s2=source.espn_s2, swid=source.swid)
                           if source.espn_s2 and source.swid else None)
            return parse_espn(self._espn.league(season, source.league_id, credentials), source.league_id, season)
        except LeaguePrivate:
            raise ImportPrivate(source.league_id) from None
        except LeagueNotFound:
            raise ImportNotFound(source.league_id) from None
        except httpx.HTTPStatusError as error:
            if error.response.status_code == 404:
                raise ImportNotFound(source.league_id) from None
            raise ImportUnavailable(source.provider) from None
        except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
            raise ImportUnavailable(source.provider) from None

    def sleeper_leagues(self, username: str, season: int) -> SleeperLeagues:
        """A Sleeper user's NFL leagues in a season."""
        try:
            user = self._sleeper.user(username)
            if not isinstance(user, dict) or not user.get("user_id"):
                raise ImportNotFound(username)
            leagues = self._sleeper.user_leagues(str(user["user_id"]), season)
            choices = [
                SleeperLeagueChoice(league_id=str(item["league_id"]), name=_name(item.get("name"), "Sleeper league"),
                                    season=int(item.get("season") or season), teams=item.get("total_rosters"))
                for item in leagues if isinstance(item, dict) and str(item.get("league_id", "")).isdigit()
            ]
        except httpx.HTTPStatusError as error:
            if error.response.status_code == 404:
                raise ImportNotFound(username) from None
            raise ImportUnavailable("sleeper") from None
        except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
            raise ImportUnavailable("sleeper") from None
        return SleeperLeagues(username=username, season=season, leagues=choices)
