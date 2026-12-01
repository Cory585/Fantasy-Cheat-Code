"""The weekly injury report for fantasy players, and who is new on it.

Built from the collected `injuries` table (nflverse's weekly practice and game-status
reports, matched to our players through `players.espn_id`). A player is on a week's report
when they have a game status (Out, Doubtful, Questionable) or missed or were limited in
practice with an injury (rest days don't count). They're **new** that week when they
weren't on their team's previous report (the week before, or before the team's bye).

Players with a synced injury status (injured reserve, out) who don't appear on the latest
report are still listed, from the sync, since teams stop listing players once they're on IR.
Without a collected database, that synced status is all there is.
"""

import sqlite3
from dataclasses import dataclass, field

from app.models.injuries import InjuryEntry
from app.models.player import Player, Position
from app.services.tags import INJURY_STATUSES

REST = "not injury related"
PRACTICE = {
    "Did Not Participate In Practice": "Did not practice",
    "Limited Participation in Practice": "Limited in practice",
    "Full Participation in Practice": "Full practice",
}
# Game statuses the report can give; anything else (e.g. an old "Note") is no status.
GAME_STATUSES = {"Out", "Doubtful", "Questionable"}
# Synced statuses added to the latest report for players teams no longer list.
LONG_TERM = {"Injured reserve", "Out"}
# Most serious first, for ordering a report.
SEVERITY = {"Injured reserve": 0, "Out": 1, "Doubtful": 2, "Questionable": 3, None: 4}


@dataclass(frozen=True)
class _Row:
    status: str | None
    practice: str | None
    injury: str | None


def _injured(row: _Row) -> bool:
    if row.status:
        return True
    resting = (row.injury or "").lower().startswith(REST)
    return row.practice in ("Did not practice", "Limited in practice") and not resting


@dataclass
class InjuryReports:
    """Every regular-season week's report for one season, keyed by week."""

    season: int | None
    weeks: dict[int, list[InjuryEntry]]
    synced: list[InjuryEntry]  # from the sync's injury status, for players off the latest report
    # Teams without a report in the latest week yet (they play later, or are on bye) keep their
    # most recent report in the latest view, so it isn't just the teams that filed first.
    carried: list[InjuryEntry] = field(default_factory=list)

    def latest_week(self) -> int | None:
        return max(self.weeks) if self.weeks else None

    def week(self, week: int | None) -> list[InjuryEntry]:
        """That week's report; for the latest week, plus long-term injuries (IR, out) from the
        sync. Without any report, every synced status is listed."""
        if week is None:
            entries = list(self.synced)
        else:
            entries = list(self.weeks.get(week, []))
            if week == self.latest_week():
                # Only long-term statuses: a synced Questionable or Doubtful that's missing from
                # the report is newer than it, so it isn't "still on the report".
                listed = {e.player_id for e in entries}
                entries += [e for e in self.carried if e.player_id not in listed]
                listed |= {e.player_id for e in self.carried}
                entries += [e for e in self.synced if e.player_id not in listed and e.status in LONG_TERM]
        return sorted(entries, key=lambda e: (not e.new, SEVERITY.get(e.status, 4), e.player_id))


def synced_entries(players: list[Player]) -> list[InjuryEntry]:
    out = []
    for player in players:
        status = INJURY_STATUSES.get((player.injury_status or "").upper())
        if status and player.position != Position.DST:
            out.append(InjuryEntry(player_id=player.id, status=status, source="status"))
    return out


def build_reports(conn: sqlite3.Connection | None, season: int | None, players: list[Player]) -> InjuryReports:
    synced = synced_entries(players)
    if conn is None or season is None:
        return InjuryReports(season, {}, synced)
    ours = {p.espn_id: p.id for p in players if p.espn_id and p.position != Position.DST}
    gsis_to_id = {gsis: ours[espn] for espn, gsis in conn.execute(
        "SELECT espn_id, gsis_id FROM players WHERE espn_id IS NOT NULL") if espn in ours}
    by_week: dict[int, dict[str, _Row]] = {}
    team_of: dict[tuple[int, str], str] = {}
    team_weeks: dict[str, list[int]] = {}  # weeks each team filed a report, in order
    for gsis, week, team, status, practice, injury in conn.execute(
            "SELECT gsis_id, week, team, report_status, practice_status, primary_injury FROM injuries "
            "WHERE season = ? AND season_type = 'REG' ORDER BY week", (season,)):
        if not team_weeks.setdefault(team, []) or team_weeks[team][-1] != week:
            team_weeks[team].append(week)
        player_id = gsis_to_id.get(gsis)
        if player_id is None:
            continue
        row = _Row(status if status in GAME_STATUSES else None, PRACTICE.get(practice, practice), injury)
        if _injured(row):
            by_week.setdefault(week, {})[player_id] = row
            team_of[(week, player_id)] = team

    def previous(team: str, week: int) -> int | None:
        earlier = [w for w in team_weeks.get(team, []) if w < week]
        return earlier[-1] if earlier else None

    weeks: dict[int, list[InjuryEntry]] = {}
    for week, rows in by_week.items():
        entries = []
        for player_id, row in rows.items():
            # A team's first report of the season has nothing before it, so nobody is "new" then.
            # A player who changed teams is compared with their new team's previous report.
            before_week = previous(team_of[(week, player_id)], week)
            before = by_week.get(before_week, {}) if before_week is not None else None
            earlier = before.get(player_id) if before else None
            entries.append(InjuryEntry(
                player_id=player_id, status=row.status, practice=row.practice, injury=row.injury,
                new=before is not None and earlier is None,
                last_week=(earlier.status or earlier.practice) if earlier else None,
                week=week, source="report",
            ))
        weeks[week] = entries

    # A team whose latest report is from an earlier week (it hasn't filed this week's yet, or
    # is on bye) carries that report into the latest view, if it's from the last two weeks.
    carried: list[InjuryEntry] = []
    if weeks:
        latest = max(weeks)
        for team, filed in team_weeks.items():
            last = filed[-1]
            if last < latest and last >= latest - 2:
                carried += [e for e in weeks.get(last, []) if team_of.get((last, e.player_id)) == team]
    return InjuryReports(season, weeks, synced, carried)
