"""How widely players are rostered in ESPN leagues, from the collected market snapshots."""

import sqlite3
from dataclasses import dataclass, field

from app.models.player import Player, Position


@dataclass(frozen=True)
class Ownership:
    percent: float  # of ESPN leagues that roster him, 0 to 100
    change: float  # points gained (or lost) in the latest daily snapshot


@dataclass(frozen=True)
class OwnershipTable:
    players: dict[int, Ownership] = field(default_factory=dict)  # by ESPN id
    defenses: dict[str, Ownership] = field(default_factory=dict)  # by team: our defenses have no ESPN id

    def __bool__(self) -> bool:
        return bool(self.players or self.defenses)

    def get(self, player: Player) -> Ownership | None:
        if player.position == Position.DST:
            return self.defenses.get(player.team)
        return self.players.get(player.espn_id) if player.espn_id is not None else None


def load_ownership(conn: sqlite3.Connection) -> OwnershipTable:
    """The most recent snapshot; empty if the market table hasn't been collected."""
    try:
        rows = conn.execute(
            """
            SELECT espn_id, position, team, percent_owned, percent_change FROM espn_player_market
            WHERE snapshot_date = (SELECT MAX(snapshot_date) FROM espn_player_market)
              AND percent_owned IS NOT NULL
            """
        ).fetchall()
    except sqlite3.OperationalError:  # no such table
        return OwnershipTable()
    table = OwnershipTable()
    for espn_id, position, team, percent, change in rows:
        owned = Ownership(float(percent), float(change or 0.0))
        if position == Position.DST.value:
            table.defenses[team] = owned
        else:
            table.players[int(espn_id)] = owned
    return table
