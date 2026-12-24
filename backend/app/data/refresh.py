"""Keep the synced and collected data fresh.

The sync (player pool, projections, injury report) and the collect (stats, schedules, ADP,
weather) are the only jobs that read outside providers. Run by hand, the data falls a week
behind by the next game day: rest-of-season totals and the injury report go stale on every page.

Once, from `backend/` (e.g. from cron or Task Scheduler):

    python -m app.data.refresh

While the API runs, a background thread runs both jobs every AUTO_REFRESH_HOURS (6 by default;
0 turns it off), and sooner when someone opens a page and the data is older than
REFRESH_ON_OPEN_HOURS (3 by default). Requests keep reading the current files while a refresh
runs; both jobs swap their results in when done, and the API reloads files that changed.

Each refresh:
  * syncs in the scoring format the current cache was synced in (PPR without a cache), so a
    half-PPR setup stays half PPR;
  * collects the datasets that change during the week every time, and the heavy or slow-moving
    ones (play-by-play, rosters, combine, teams) at most once a day;
  * records when it ran in `refresh_state.json` next to the cache, so a restart (or a sync that
    keeps failing, as it does past the last week of the season) doesn't refresh again at once.
    One that couldn't reach a provider for the sync is tried again after RETRY_HOURS;
  * holds `refresh.lock` next to the cache while it runs, so several API workers, or a cron run
    alongside them, never refresh at the same time. The lock's time is kept current while the
    run is alive, so one left by a server stopped mid-refresh is soon taken over.
"""

import json
import logging
import os
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from app.config import settings
from app.data import db
from app.data.collect import ALL_DATASETS, collect, current_season
from app.data.sync import SyncError, sync
from app.models.trade import ScoringFormat

log = logging.getLogger(__name__)

# Collected at most once a day: large (play-by-play is ~19 MB) or barely changing in season.
DAILY_DATASETS = ("teams", "players", "combine", "playcalling")
FREQUENT_DATASETS = tuple(d for d in ALL_DATASETS if d not in DAILY_DATASETS)
DAILY_HOURS = 24
# How soon to try again when the sync couldn't read a provider (offline, say).
RETRY_HOURS = 0.5
# A running refresh touches its lock this often. A lock untouched for STALE_LOCK_SECONDS was
# left by a run that died; it's taken over.
LOCK_TOUCH_SECONDS = 30
STALE_LOCK_SECONDS = 180
# The longest the refresher sleeps before looking at the clock again, so a refresh that came
# due while the computer was asleep runs soon after it wakes.
CHECK_SECONDS = 60


def _state_path(cache_path: Path) -> Path:
    return cache_path.with_name("refresh_state.json")


def _lock_path(cache_path: Path) -> Path:
    return cache_path.with_name("refresh.lock")


def read_state(cache_path: Path) -> dict:
    try:
        state = json.loads(_state_path(cache_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def _write_state(cache_path: Path, state: dict) -> None:
    path = _state_path(cache_path)
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(json.dumps(state), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as error:
        log.warning("Couldn't record the refresh in %s: %s", path, error)


def _hours_since(stamp: object, now: datetime) -> float | None:
    if not isinstance(stamp, str):
        return None
    try:
        then = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    if then.tzinfo is None:
        then = then.replace(tzinfo=timezone.utc)
    return (now - then).total_seconds() / 3600


def cached_scoring(cache_path: Path) -> ScoringFormat:
    """The scoring format the current cache was synced in (the default without one)."""
    try:
        return ScoringFormat(json.loads(cache_path.read_text(encoding="utf-8"))["scoring"])
    except (OSError, ValueError, KeyError, TypeError):
        return ScoringFormat(settings.default_scoring)


def cache_age_hours(path: Path, now: datetime | None = None) -> float | None:
    """Hours since the player cache at `path` was synced, or None if it's missing or unreadable."""
    try:
        synced_at = json.loads(path.read_text(encoding="utf-8"))["synced_at"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return _hours_since(synced_at, now or datetime.now(timezone.utc))


def hours_since_refresh(cache_path: Path, now: datetime | None = None) -> float | None:
    """Hours since the last refresh ran (worked or not), or since the cache was synced by hand,
    whichever is more recent. None when neither is known."""
    now = now or datetime.now(timezone.utc)
    ages = [a for a in (_hours_since(read_state(cache_path).get("last_run"), now), cache_age_hours(cache_path, now))
            if a is not None]
    return min(ages) if ages else None


def refresh_running(cache_path: Path) -> bool:
    """Whether some process (this one, another worker, a cron run) is refreshing now."""
    try:
        return time.time() - _lock_path(cache_path).stat().st_mtime <= STALE_LOCK_SECONDS
    except OSError:
        return False


class _Lock:
    """An exclusive lock file, so only one process refreshes at a time."""

    def __init__(self, path: Path):
        self.path = path
        self.held = False
        self._released = threading.Event()

    def _keep_current(self) -> None:
        while not self._released.wait(LOCK_TOUCH_SECONDS):
            try:
                os.utime(self.path)
            except OSError:
                pass  # a missed touch is harmless: several fit before the lock counts as stale

    def acquire(self) -> bool:
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                try:
                    stale = time.time() - self.path.stat().st_mtime > STALE_LOCK_SECONDS
                except OSError:
                    continue  # removed meanwhile: try again
                if not stale:
                    return False
                try:
                    self.path.unlink()
                except OSError:
                    return False
                continue
            except OSError as error:
                log.warning("Couldn't take the refresh lock %s: %s", self.path, error)
                return False
            with os.fdopen(fd, "w") as handle:
                handle.write(str(os.getpid()))
            self.held = True
            threading.Thread(target=self._keep_current, name="refresh-lock", daemon=True).start()
            return True
        return False

    def release(self) -> None:
        if self.held:
            self._released.set()
            try:
                self.path.unlink()
            except OSError:
                pass
            self.held = False


def refresh_once(cache_path: Path | None = None, database_path: Path | None = None) -> bool:
    """Sync, then collect the current season. True if both worked; a failure is logged, and the
    files it would have replaced keep serving. False without running if another refresh holds
    the lock."""
    cache_path = cache_path or settings.player_cache_path
    database_path = database_path or settings.database_path
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    lock = _Lock(_lock_path(cache_path))
    if not lock.acquire():
        log.info("Refresh skipped: another refresh is running (%s)", lock.path)
        return False
    try:
        now = datetime.now(timezone.utc)
        state = read_state(cache_path)
        ok = True
        retry = False
        try:
            sync(cache_path, cached_scoring(cache_path))
        except SyncError as error:
            log.error("Refresh: sync failed: %s", error)
            ok = False
        except Exception:  # noqa: BLE001 - a network or provider error mustn't kill the refresher
            log.exception("Refresh: sync failed")
            ok = False
            retry = True

        since_full = _hours_since(state.get("last_full_collect"), now)
        full = since_full is None or since_full >= DAILY_HOURS
        datasets = list(ALL_DATASETS if full else FREQUENT_DATASETS)
        try:
            conn = db.connect(database_path)
            try:
                results = collect(datasets, [current_season()], conn)
            finally:
                conn.close()
            failed = [key for key, result in results.items() if isinstance(result, Exception)]
            if failed:
                log.error("Refresh: collect failed for %s", ", ".join(failed))
                ok = False
        except Exception:  # noqa: BLE001
            log.exception("Refresh: collect failed")
            ok = False
            full = False

        state["last_run"] = now.isoformat()
        state["retry"] = retry
        if full:
            state["last_full_collect"] = now.isoformat()
        _write_state(cache_path, state)
        return ok
    finally:
        lock.release()


class Refresher:
    """Runs `job` on a daemon thread whenever nothing has refreshed (or synced) the data for
    `hours`: right away if that's already so, otherwise when it comes due. `opened` (someone
    opened a page) runs it early when the data is older than `open_hours` (0: never)."""

    def __init__(self, hours: float, job: Callable[[], bool] = refresh_once,
                 cache_path: Path | None = None, open_hours: float = 0):
        if hours <= 0:
            raise ValueError("hours must be positive")
        self.hours = hours
        self.open_hours = open_hours
        self.job = job
        self.cache_path = cache_path or settings.player_cache_path
        self.runs = 0
        self._stop = threading.Event()
        self._wake = threading.Event()  # set to end the thread's sleep: stopping, or `opened`
        self._asked = False  # `opened` wants a refresh the thread hasn't finished yet
        self._last_try: float | None = None  # when the last job here ended (time.time)
        self._thread: threading.Thread | None = None

    def first_delay(self) -> float:
        """Seconds until the data is due for a refresh (0 when it already is)."""
        return self._delay(self.hours)

    def _delay(self, hours: float) -> float:
        if read_state(self.cache_path).get("retry"):
            hours = min(hours, RETRY_HOURS)
        age = hours_since_refresh(self.cache_path)
        if age is None or age >= hours:
            return 0.0
        return (hours - age) * 3600

    def opened(self) -> bool:
        """Call when someone opens a page: starts a refresh in the background if the data is
        older than `open_hours`. True while a refresh is running or about to."""
        if self._asked or refresh_running(self.cache_path):
            return True
        if self.open_hours <= 0 or self._thread is None or self._stop.is_set():
            return False
        # The last try counts even if it couldn't be recorded, so visits can't keep it running.
        if self._last_try is not None and time.time() - self._last_try < min(self.open_hours, RETRY_HOURS) * 3600:
            return False
        if self._delay(self.open_hours) > 0:
            return False
        self._asked = True
        self._wake.set()
        return True

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="data-refresh", daemon=True)
            self._thread.start()

    def stop(self, timeout: float | None = None) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def _run(self) -> None:
        delay = self.first_delay()
        log.info("Data refresh every %g hours; next in %.0f minutes", self.hours, delay / 60)
        while True:
            self._sleep(delay)
            if self._stop.is_set():
                return
            # Another worker or a cron run may have refreshed meanwhile: then wait for the next.
            if not self._asked:
                delay = self.first_delay()
                if delay > 0:
                    continue
            try:
                self.job()
            except Exception:  # noqa: BLE001 - keep refreshing on schedule
                log.exception("Data refresh failed")
            self.runs += 1
            self._last_try = time.time()
            self._asked = False
            retry = read_state(self.cache_path).get("retry")
            delay = (min(self.hours, RETRY_HOURS) if retry else self.hours) * 3600

    def _sleep(self, seconds: float) -> None:
        """Until `seconds` have passed by the clock, or `_wake` is set. In short waits, since a
        wait doesn't count time the computer spends asleep."""
        until = time.time() + seconds
        while (left := until - time.time()) > 0:
            if self._wake.wait(min(left, CHECK_SECONDS)):
                break
        self._wake.clear()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    raise SystemExit(0 if refresh_once() else 1)


if __name__ == "__main__":
    main()
