"""Fantasy playoff schedules (weeks 15-17 by default): how kind each team's playoff opponents
are to each position.

Built from the collected schedule and the same per-position defense factors as strength of
schedule (`app/services/outlook.py`): how many fantasy points each defense allows to the
position, relative to the league average and shrunk toward average early in the season. Each
playoff game is graded by where the opponent ranks: the 8 most generous of 32 defenses are
easy, the 8 stingiest hard (the same bands as the schedule chips). A team's playoff schedule
is the mean factor over its playoff weeks, ranked across the league. A bye counts as a factor
of 0 (no points that week), since a bye in the fantasy playoffs costs a whole week.
"""

from collections.abc import Iterable

from app.models.player import Position
from app.models.playoffs import Grade, PlayoffGame, PlayoffSchedule
from app.services.matchups import MatchupData
from app.services.outlook import schedule_label

DEFAULT_WEEKS = (15, 17)
TAG_BAND = 5  # top/bottom 5 schedules get the "Easy/Tough playoff schedule" tags
MIN_TAG_TEAMS = 10


def _grade(rank: int | None, teams: int) -> Grade | None:
    label = schedule_label(rank, teams)
    return Grade(label) if label else None


def _ranks(factors: dict[str, float]) -> dict[str, int]:
    """1 = the most generous (highest factor)."""
    return {team: i + 1 for i, team in enumerate(sorted(factors, key=lambda t: factors[t], reverse=True))}


def playoff_schedules(matchups: MatchupData, weeks: tuple[int, int] = DEFAULT_WEEKS,
                      positions: Iterable[Position] = tuple(Position)) -> dict[Position, dict[str, PlayoffSchedule]]:
    """Position -> team -> its playoff schedule. Empty without a collected schedule."""
    first, last = weeks
    result: dict[Position, dict[str, PlayoffSchedule]] = {}
    for position in positions:
        factors = matchups.defense_factors.get(position) or {}
        opponent_ranks = _ranks(factors)
        schedules: dict[str, PlayoffSchedule] = {}
        means: dict[str, float] = {}
        for team, by_week in matchups.schedule.items():
            games, faced = [], []
            for week in range(first, last + 1):
                game = by_week.get(week)
                if game is None:
                    games.append(PlayoffGame(week=week))
                    faced.append(0.0)  # a bye scores nothing
                    continue
                rank = opponent_ranks.get(game.opponent)
                teams = len(opponent_ranks) if rank else 0
                games.append(PlayoffGame(week=week, opponent=game.opponent, home=game.home, rank=rank, teams=teams,
                                         grade=_grade(rank, teams)))
                # An opponent with no factor (a position without defense factors, like K) is left
                # out of the mean rather than counted as 0 the way a bye is.
                if game.opponent in factors:
                    faced.append(factors[game.opponent])
            if any(faced):  # a team with only byes (or opponents without factors) isn't ranked
                means[team] = sum(faced) / len(faced)
            schedules[team] = PlayoffSchedule(weeks=weeks, games=games, byes=[g.week for g in games if g.opponent is None],
                                              factor=round(means[team], 3) if team in means else None)
        team_ranks = _ranks(means)
        for team, rank in team_ranks.items():
            schedules[team].rank, schedules[team].teams = rank, len(team_ranks)
            schedules[team].grade = _grade(rank, len(team_ranks))
        result[position] = schedules
    return result


def playoff_tag(schedule: PlayoffSchedule | None) -> tuple[str, str] | None:
    """("easy_playoffs" or "tough_playoffs", detail) for the 5 easiest or hardest playoff
    schedules at a position. A team with a playoff bye never counts as easy."""
    if schedule is None or schedule.rank is None or schedule.teams < MIN_TAG_TEAMS:
        return None
    first, last = schedule.weeks
    span = f"weeks {first}-{last}"
    if schedule.rank <= TAG_BAND and not schedule.byes:
        return "easy_playoffs", f"#{schedule.rank} easiest of {schedule.teams}, {span}"
    if schedule.rank > schedule.teams - TAG_BAND:
        hardest = schedule.teams - schedule.rank + 1
        bye = f" (the bye in week {', '.join(map(str, schedule.byes))} counts as 0 points)" if schedule.byes else ""
        return "tough_playoffs", f"#{hardest} hardest of {schedule.teams}, {span}{bye}"
    return None
