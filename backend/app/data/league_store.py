"""SQLite store of what's saved on each profile (`backend/data/leagues.db`, gitignored):
its leagues, flagged players, and saved Player finder searches.

There are no accounts. A profile is a random key the browser makes and keeps; the server
stores only its SHA-256 (`owner`), and every query is scoped to it. Kept apart from
`fantasy.db`, which the API reloads whenever it changes.

Unlike the profile cache, failures here aren't hidden: a league that silently didn't save
would lose someone's roster. They raise `LeagueStoreError`, which the API turns into a 503.
"""

import hashlib
import json
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError

from app.models.flags import Flag
from app.models.league import League, LeagueImport, LeagueSettings
from app.models.league_import import LeagueMate
from app.models.searches import SavedSearch, SearchFilters

SCHEMA = """
CREATE TABLE IF NOT EXISTS leagues (
    id          TEXT PRIMARY KEY,
    owner       TEXT NOT NULL,      -- SHA-256 hex of the profile key
    name        TEXT NOT NULL,
    slots       TEXT NOT NULL,      -- JSON {slot: count}
    roster      TEXT NOT NULL,      -- JSON [player id]
    created_at  REAL NOT NULL,      -- unix time
    updated_at  REAL NOT NULL,
    version     INTEGER NOT NULL DEFAULT 1, -- goes up by one with each save
    settings    TEXT,                       -- JSON LeagueSettings; NULL = the defaults
    imported    TEXT                        -- JSON LeagueImport; NULL = never imported
);
CREATE INDEX IF NOT EXISTS leagues_by_owner ON leagues (owner, created_at);
-- Every team in an imported league, read-only (see app/api/league_import.py). Replaced by
-- each import, and removed with the league.
CREATE TABLE IF NOT EXISTS league_mates (
    league_id   TEXT NOT NULL,
    owner       TEXT NOT NULL,      -- SHA-256 hex of the profile key (the league's owner)
    team_id     TEXT NOT NULL,      -- the provider's team id
    name        TEXT NOT NULL,
    manager     TEXT,               -- the team's manager, as the provider names them
    roster      TEXT NOT NULL,      -- JSON [player id]
    waiver      INTEGER,            -- waiver position, 1 = first claim; NULL = none (FAAB)
    mine        INTEGER NOT NULL,   -- 1 for the profile's own team
    PRIMARY KEY (league_id, team_id)
);
CREATE INDEX IF NOT EXISTS league_mates_by_owner ON league_mates (owner, league_id);
-- Players flagged on a profile: waiver targets to keep an eye on (see app/api/flags.py).
CREATE TABLE IF NOT EXISTS flags (
    owner       TEXT NOT NULL,      -- SHA-256 hex of the profile key
    player_id   TEXT NOT NULL,
    added_at    REAL NOT NULL,      -- unix time
    note        TEXT,               -- private note, plain text (see app/models/flags.py)
    PRIMARY KEY (owner, player_id)
);
-- Player finder searches saved on a profile (see app/api/searches.py).
CREATE TABLE IF NOT EXISTS searches (
    id          TEXT PRIMARY KEY,
    owner       TEXT NOT NULL,      -- SHA-256 hex of the profile key
    name        TEXT NOT NULL,
    filters     TEXT NOT NULL,      -- JSON SearchFilters
    players     TEXT NOT NULL,      -- JSON [player id] that matched when saved
    created_at  REAL NOT NULL,      -- unix time
    updated_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS searches_by_owner ON searches (owner, created_at);
"""


class LeagueStoreError(Exception):
    """The store couldn't be read or written."""


class LeagueConflict(Exception):
    """The league was saved since the version the client last saw. Holds the current league."""

    def __init__(self, current: League):
        super().__init__(f"league {current.id} is at version {current.version}")
        self.current = current


class LeagueLimitReached(Exception):
    """The profile already has the most leagues allowed."""


class StoreFull(Exception):
    """The server holds the most leagues it's configured to keep."""


class FlagLimitReached(Exception):
    """The profile already has the most flagged players allowed."""


class SearchLimitReached(Exception):
    """The profile already has the most saved searches allowed."""


def owner_for(profile_key: str) -> str:
    return hashlib.sha256(profile_key.encode()).hexdigest()


def _iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _settings(text: str | None) -> LeagueSettings:
    """A league's settings. Settings saved under rules that have since got stricter read as the
    defaults, not as they were saved: pages send settings back with each save, so an echoed
    invalid value would make every later save of the league fail."""
    if not text:
        return LeagueSettings()
    try:
        return LeagueSettings.model_validate_json(text)
    except ValidationError:
        return LeagueSettings()


def _imported(text: str | None) -> LeagueImport | None:
    """Where a league was imported from. One that no longer reads (the model got stricter)
    reads as never imported: the league itself is still there, and importing again fixes it."""
    if not text:
        return None
    try:
        return LeagueImport.model_validate_json(text)
    except ValidationError:
        return None


def _league(row) -> League:
    league_id, name, slots, roster, created, updated, settings, imported, version = row
    return League(id=league_id, name=name, slots=json.loads(slots), roster=json.loads(roster),
                  settings=_settings(settings), imported=_imported(imported), created=_iso(created),
                  updated=_iso(updated), version=version)


# `version` stays last: `update` reads it as the row's final column.
COLUMNS = "id, name, slots, roster, created_at, updated_at, settings, imported, version"
SEARCH_COLUMNS = "id, name, filters, players, created_at, updated_at"


def _search_filters(text: str) -> SearchFilters:
    """A saved search's filters. One saved under rules that have since got stricter (fewer
    tags allowed, say) is still read as it was saved, not refused: saving it again applies the
    new rules."""
    try:
        return SearchFilters.model_validate_json(text)
    except ValidationError:
        return SearchFilters.model_construct(**json.loads(text))


def _search(row) -> SavedSearch:
    search_id, name, filters, players, created, updated = row
    return SavedSearch(
        id=search_id, name=name, filters=_search_filters(filters), players=json.loads(players),
        created=_iso(created), updated=_iso(updated))


def _settings_json(settings: LeagueSettings | None) -> str | None:
    return settings.model_dump_json() if settings is not None else None


def _add_column(conn: sqlite3.Connection, sql: str) -> None:
    """Runs an `ALTER TABLE ... ADD COLUMN`. Safe to run more than once, and when another
    process adds the column at the same moment."""
    try:
        conn.execute(sql)
    except sqlite3.OperationalError as error:
        if "duplicate column" not in str(error).lower():
            raise


def add_version_column(conn: sqlite3.Connection) -> None:
    """Gives a database made before leagues had versions its `version` column."""
    _add_column(conn, "ALTER TABLE leagues ADD COLUMN version INTEGER NOT NULL DEFAULT 1")


def migrate(conn: sqlite3.Connection) -> None:
    """Brings a database made by an older version of the site up to the current SCHEMA."""
    add_version_column(conn)
    _add_column(conn, "ALTER TABLE flags ADD COLUMN note TEXT")
    _add_column(conn, "ALTER TABLE leagues ADD COLUMN settings TEXT")
    _add_column(conn, "ALTER TABLE leagues ADD COLUMN imported TEXT")


class LeagueStore:
    def __init__(self, path: Path, max_total: int = 100_000, max_flags_total: int = 1_000_000,
                 max_searches_total: int = 200_000, max_mates_total: int = 500_000):
        self._path = path
        self._max_total = max_total
        self._max_mates_total = max_mates_total
        self._max_flags_total = max_flags_total
        self._max_searches_total = max_searches_total
        # Flags across every profile, counted once and then kept up to date with each change
        # (under the lock), so a new flag doesn't count the whole table every time.
        self._flags_total: int | None = None
        self._lock = threading.Lock()
        self._migrated = False

    def _connect(self) -> sqlite3.Connection:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self._path, timeout=5, isolation_level=None)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)
            if not self._migrated:
                migrate(conn)
                self._migrated = True
        except sqlite3.Error:
            conn.close()
            raise
        return conn

    def _run(self, work):
        try:
            with self._lock:
                conn = self._connect()
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        result = work(conn)
                    except BaseException:
                        conn.execute("ROLLBACK")
                        raise
                    conn.execute("COMMIT")
                    return result
                finally:
                    conn.close()
        except (sqlite3.Error, OSError, ValueError) as error:
            raise LeagueStoreError(str(error)) from error

    def list(self, owner: str) -> list[League]:
        rows = self._run(lambda conn: conn.execute(
            f"SELECT {COLUMNS} FROM leagues WHERE owner = ? ORDER BY created_at, id", (owner,)).fetchall())  # noqa: S608 - COLUMNS is a constant
        return [_league(row) for row in rows]

    def get(self, owner: str, league_id: str) -> League | None:
        row = self._run(lambda conn: conn.execute(
            f"SELECT {COLUMNS} FROM leagues WHERE owner = ? AND id = ?", (owner, league_id)).fetchone())  # noqa: S608 - COLUMNS is a constant
        return _league(row) if row else None

    def create(self, owner: str, name: str, slots: dict[str, int], roster: list[str], limit: int,
               settings: LeagueSettings | None = None) -> League:
        """Adds a league. The count and the insert share a transaction, so two requests at
        once can't both slip in under the limit."""

        def work(conn):
            (count,) = conn.execute("SELECT COUNT(*) FROM leagues WHERE owner = ?", (owner,)).fetchone()
            if count >= limit:
                raise LeagueLimitReached
            (total,) = conn.execute("SELECT COUNT(*) FROM leagues").fetchone()
            if total >= self._max_total:
                raise StoreFull
            now = time.time()
            league_id = secrets.token_urlsafe(9)
            conn.execute("INSERT INTO leagues (id, owner, name, slots, roster, settings, created_at, updated_at) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         (league_id, owner, name, json.dumps(slots), json.dumps(roster),
                          _settings_json(settings), now, now))
            return conn.execute(f"SELECT {COLUMNS} FROM leagues WHERE id = ?", (league_id,)).fetchone()  # noqa: S608 - COLUMNS is a constant

        return _league(self._run(work))

    def update(self, owner: str, league_id: str, name: str, slots: dict[str, int], roster: list[str],
               expected_version: int | None = None, settings: LeagueSettings | None = None) -> League | None:
        """Replaces a league (None if it isn't on the profile); `settings` of None keeps the
        league's current settings. With `expected_version`, the save
        only goes through if the league is still at that version; otherwise it raises
        `LeagueConflict` with the current league. The check and the write share a transaction."""

        def work(conn):
            current = conn.execute(
                f"SELECT {COLUMNS} FROM leagues WHERE owner = ? AND id = ?", (owner, league_id)).fetchone()  # noqa: S608 - COLUMNS is a constant
            if current is None:
                return None
            if expected_version is not None and current[-1] != expected_version:
                raise LeagueConflict(_league(current))
            conn.execute(
                "UPDATE leagues SET name = ?, slots = ?, roster = ?, settings = COALESCE(?, settings), "
                "updated_at = ?, version = version + 1 WHERE owner = ? AND id = ?",
                (name, json.dumps(slots), json.dumps(roster), _settings_json(settings), time.time(),
                 owner, league_id))
            return conn.execute(f"SELECT {COLUMNS} FROM leagues WHERE id = ?", (league_id,)).fetchone()  # noqa: S608 - COLUMNS is a constant

        row = self._run(work)
        return _league(row) if row else None

    def delete(self, owner: str, league_id: str) -> bool:
        def work(conn):
            conn.execute("DELETE FROM league_mates WHERE owner = ? AND league_id = ?", (owner, league_id))
            return conn.execute("DELETE FROM leagues WHERE owner = ? AND id = ?", (owner, league_id)).rowcount

        return self._run(work) > 0

    # ---------- Imported leagues ----------

    def import_league(self, owner: str, league_id: str, first_name: str, slots: dict[str, int] | None,
                      roster: list[str], settings: dict, imported: LeagueImport, mates: list[LeagueMate],
                      expected_version: int | None = None) -> League | None:
        """Saves an import: the league's roster, where it came from, and every team's roster in
        place of the last import's. One transaction, with the same version check (and
        `LeagueConflict`) as `update`; None if the league isn't on the profile.

        What the import leaves alone is read inside the transaction, not before it (the provider
        can take seconds to answer, and a save in between must not be undone): `settings` holds
        only the settings the provider has, applied over the league's current ones; `slots` of
        None keeps the league's lineup spots; `first_name` names a league never imported before
        and a rename sticks after that.

        Raises `StoreFull` when the saved teams across all profiles would pass the limit."""

        def work(conn):
            current = conn.execute(
                f"SELECT {COLUMNS} FROM leagues WHERE owner = ? AND id = ?", (owner, league_id)).fetchone()  # noqa: S608 - COLUMNS is a constant
            if current is None:
                return None
            if expected_version is not None and current[-1] != expected_version:
                raise LeagueConflict(_league(current))
            (others,) = conn.execute("SELECT COUNT(*) FROM league_mates WHERE league_id != ?", (league_id,)).fetchone()
            if others + len(mates) > self._max_mates_total:
                raise StoreFull
            league = _league(current)
            merged = LeagueSettings.model_validate({**league.settings.model_dump(), **settings})
            conn.execute(
                "UPDATE leagues SET name = ?, slots = ?, roster = ?, settings = ?, imported = ?, "
                "updated_at = ?, version = version + 1 WHERE owner = ? AND id = ?",
                (first_name if league.imported is None else league.name,
                 json.dumps(league.slots if slots is None else slots), json.dumps(roster),
                 merged.model_dump_json(), imported.model_dump_json(), time.time(), owner, league_id))
            conn.execute("DELETE FROM league_mates WHERE owner = ? AND league_id = ?", (owner, league_id))
            conn.executemany(
                "INSERT INTO league_mates (league_id, owner, team_id, name, manager, roster, waiver, mine) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [(league_id, owner, m.id, m.name, m.owner, json.dumps(m.roster), m.waiver_position, int(m.mine))
                 for m in mates])
            return conn.execute(f"SELECT {COLUMNS} FROM leagues WHERE id = ?", (league_id,)).fetchone()  # noqa: S608 - COLUMNS is a constant

        row = self._run(work)
        return _league(row) if row else None

    def list_mates(self, owner: str, league_id: str) -> list[LeagueMate]:
        """Every team saved by the league's last import, yours first, then by waiver order."""
        rows = self._run(lambda conn: conn.execute(
            "SELECT team_id, name, manager, roster, waiver, mine FROM league_mates WHERE owner = ? AND league_id = ? "
            "ORDER BY mine DESC, waiver IS NULL, waiver, name", (owner, league_id)).fetchall())
        return [LeagueMate(id=team_id, name=name, owner=manager, roster=json.loads(roster), waiver_position=waiver,
                           mine=bool(mine)) for team_id, name, manager, roster, waiver, mine in rows]

    # ---------- Flagged players ----------

    def list_flags(self, owner: str) -> list[Flag]:
        """The profile's flagged players, most recently flagged first."""
        rows = self._run(lambda conn: conn.execute(
            "SELECT player_id, added_at, note FROM flags WHERE owner = ? ORDER BY added_at DESC, player_id",
            (owner,)).fetchall())
        return [Flag(player_id=player_id, added=_iso(added), note=note) for player_id, added, note in rows]

    def add_flag(self, owner: str, player_id: str, limit: int, note: str | None = None,
                 set_note: bool = False) -> list[Flag]:
        """Flags a player (flagging one twice keeps the first time). With `set_note`, the
        flag's note becomes `note` (None clears it); otherwise a flag's note is kept. The count
        and the insert share a transaction, so two requests at once can't both slip in under
        the limit."""

        def work(conn):
            if conn.execute("SELECT 1 FROM flags WHERE owner = ? AND player_id = ?", (owner, player_id)).fetchone():
                if set_note:
                    conn.execute("UPDATE flags SET note = ? WHERE owner = ? AND player_id = ?",
                                 (note, owner, player_id))
                return
            (count,) = conn.execute("SELECT COUNT(*) FROM flags WHERE owner = ?", (owner,)).fetchone()
            if count >= limit:
                raise FlagLimitReached
            # Profile keys are made by clients, so cap the whole table too, as with leagues.
            if self._flags_total is None:
                (self._flags_total,) = conn.execute("SELECT COUNT(*) FROM flags").fetchone()
            if self._flags_total >= self._max_flags_total:
                raise StoreFull
            conn.execute("INSERT INTO flags (owner, player_id, added_at, note) VALUES (?, ?, ?, ?)",
                         (owner, player_id, time.time(), note if set_note else None))
            self._flags_total += 1

        self._run(work)
        return self.list_flags(owner)

    def remove_flag(self, owner: str, player_id: str) -> bool:
        removed = self._run(lambda conn: conn.execute(
            "DELETE FROM flags WHERE owner = ? AND player_id = ?", (owner, player_id)).rowcount)
        if removed and self._flags_total is not None:
            with self._lock:
                self._flags_total -= removed
        return removed > 0

    # ---------- Saved searches ----------

    def list_searches(self, owner: str) -> list[SavedSearch]:
        """The profile's saved searches, oldest first."""
        rows = self._run(lambda conn: conn.execute(
            f"SELECT {SEARCH_COLUMNS} FROM searches WHERE owner = ? ORDER BY created_at, id", (owner,)).fetchall())  # noqa: S608 - SEARCH_COLUMNS is a constant
        return [_search(row) for row in rows]

    def create_search(self, owner: str, name: str, filters: SearchFilters, players: list[str],
                      limit: int) -> SavedSearch:
        """Saves a search. The count and the insert share a transaction, as with leagues."""

        def work(conn):
            (count,) = conn.execute("SELECT COUNT(*) FROM searches WHERE owner = ?", (owner,)).fetchone()
            if count >= limit:
                raise SearchLimitReached
            (total,) = conn.execute("SELECT COUNT(*) FROM searches").fetchone()
            if total >= self._max_searches_total:
                raise StoreFull
            now = time.time()
            search_id = secrets.token_urlsafe(9)
            conn.execute("INSERT INTO searches (id, owner, name, filters, players, created_at, updated_at) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (search_id, owner, name, filters.model_dump_json(), json.dumps(players), now, now))
            return conn.execute(f"SELECT {SEARCH_COLUMNS} FROM searches WHERE id = ?", (search_id,)).fetchone()  # noqa: S608 - SEARCH_COLUMNS is a constant

        return _search(self._run(work))

    def update_search(self, owner: str, search_id: str, name: str | None = None,
                      filters: SearchFilters | None = None, players: list[str] | None = None) -> SavedSearch | None:
        """Changes a saved search's name and/or filters and players (None if it isn't on the
        profile). What's left as None stays as it is."""

        def work(conn):
            current = conn.execute(
                f"SELECT {SEARCH_COLUMNS} FROM searches WHERE owner = ? AND id = ?", (owner, search_id)).fetchone()  # noqa: S608 - SEARCH_COLUMNS is a constant
            if current is None:
                return None
            old = _search(current)
            conn.execute(
                "UPDATE searches SET name = ?, filters = ?, players = ?, updated_at = ? WHERE owner = ? AND id = ?",
                (name if name is not None else old.name,
                 (filters if filters is not None else old.filters).model_dump_json(),
                 json.dumps(players if players is not None else old.players),
                 time.time(), owner, search_id))
            return conn.execute(f"SELECT {SEARCH_COLUMNS} FROM searches WHERE id = ?", (search_id,)).fetchone()  # noqa: S608 - SEARCH_COLUMNS is a constant

        row = self._run(work)
        return _search(row) if row else None

    def delete_search(self, owner: str, search_id: str) -> bool:
        return self._run(lambda conn: conn.execute(
            "DELETE FROM searches WHERE owner = ? AND id = ?", (owner, search_id)).rowcount) > 0
