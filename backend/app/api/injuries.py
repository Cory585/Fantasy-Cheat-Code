"""The weekly injury report for fantasy players (see app/services/injury_report.py)."""

from fastapi import APIRouter, Depends, Query

from app.api.dependencies import get_injury_reports
from app.api.errors import ApiError
from app.models.injuries import InjuryReport
from app.services.injury_report import InjuryReports

router = APIRouter(prefix="/injuries", tags=["players"])


@router.get("", response_model=InjuryReport)
def injury_report(
    week: int | None = Query(None, ge=1, le=22, description="Report week (default: the latest)"),
    reports: InjuryReports = Depends(get_injury_reports),
) -> InjuryReport:
    """Fantasy players on a week's injury report, new injuries (not on the week before's
    report) first, then the most serious. The latest week also lists players with a synced
    injury status who are off the report (teams stop listing players on injured reserve).

    Needs the collected database (`python -m app.data.collect --datasets injuries`); without
    it, `week` is null and only synced injury statuses are listed.
    """
    weeks = sorted(reports.weeks)
    if week is not None and week not in reports.weeks:
        raise ApiError(404, "no_injury_report", f"There's no injury report for week {week}."
                       + (f" Reports cover weeks {weeks[0]}-{weeks[-1]}." if weeks else ""))
    chosen = week if week is not None else reports.latest_week()
    return InjuryReport(season=reports.season, week=chosen, weeks=weeks, players=reports.week(chosen))
