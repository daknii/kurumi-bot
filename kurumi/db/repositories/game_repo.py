from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from kurumi.db.interfaces import DatabaseProtocol

GameOutcome = Literal["win", "loss", "draw"]


@dataclass(slots=True)
class GameStatRecord:
    user_id: int
    game_type: str
    wins: int = 0
    losses: int = 0
    draws: int = 0
    current_streak: int = 0
    best_streak: int = 0
    best_score: int = 0


@dataclass(slots=True)
class SeasonalEventRecord:
    event_id: str
    name: str
    xp_multiplier: float
    coin_multiplier: float
    starts_at: str
    ends_at: str
    active: bool


class GameRepository:
    """Repository for Phase 5 game_stats, seasonal_events, and raid_boss_logs."""

    def __init__(self, db: DatabaseProtocol) -> None:
        self._db = db

    async def record_game_result_in_tx(
        self,
        conn: Any,
        user_id: int,
        game_type: str,
        outcome: GameOutcome,
        *,
        score: int = 0,
    ) -> tuple[int, int]:
        """Update game_stats atomically and return (total_wins_for_game, current_streak)."""
        uid = int(user_id)
        await conn.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (uid,))
        async with conn.execute(
            """
            SELECT wins, losses, draws, current_streak, best_streak, best_score
            FROM game_stats
            WHERE user_id = ? AND game_type = ?
            """,
            (uid, game_type),
        ) as cur:
            row = await cur.fetchone()

        wins = int(row["wins"]) if row is not None else 0
        losses = int(row["losses"]) if row is not None else 0
        draws = int(row["draws"]) if row is not None else 0
        current_streak = int(row["current_streak"]) if row is not None else 0
        best_streak = int(row["best_streak"]) if row is not None else 0
        best_score = int(row["best_score"]) if row is not None else 0

        if outcome == "win":
            wins += 1
            current_streak += 1
            if current_streak > best_streak:
                best_streak = current_streak
        elif outcome == "loss":
            losses += 1
            current_streak = 0
        else:
            draws += 1

        if score > best_score:
            best_score = int(score)

        await conn.execute(
            """
            INSERT INTO game_stats (
                user_id, game_type, wins, losses, draws,
                current_streak, best_streak, best_score
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, game_type) DO UPDATE SET
                wins = excluded.wins,
                losses = excluded.losses,
                draws = excluded.draws,
                current_streak = excluded.current_streak,
                best_streak = excluded.best_streak,
                best_score = excluded.best_score,
                updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            """,
            (uid, game_type, wins, losses, draws, current_streak, best_streak, best_score),
        )
        return wins, current_streak

    async def get_total_minigame_wins_in_tx(self, conn: Any, user_id: int) -> int:
        async with conn.execute(
            """
            SELECT COALESCE(SUM(wins), 0) AS total_wins
            FROM game_stats
            WHERE user_id = ? AND game_type != 'trivia'
            """,
            (int(user_id),),
        ) as cur:
            row = await cur.fetchone()
            return int(row["total_wins"]) if row is not None else 0

    async def get_user_game_stats(self, user_id: int) -> list[GameStatRecord]:
        async with self._db.conn.execute(
            """
            SELECT user_id, game_type, wins, losses, draws,
                   current_streak, best_streak, best_score
            FROM game_stats
            WHERE user_id = ?
            ORDER BY wins DESC, game_type ASC
            """,
            (int(user_id),),
        ) as cur:
            rows = await cur.fetchall()
        return [
            GameStatRecord(
                user_id=int(r["user_id"]),
                game_type=str(r["game_type"]),
                wins=int(r["wins"]),
                losses=int(r["losses"]),
                draws=int(r["draws"]),
                current_streak=int(r["current_streak"]),
                best_streak=int(r["best_streak"]),
                best_score=int(r["best_score"]),
            )
            for r in rows
        ]

    async def get_game_leaderboard(
        self, game_type: str, *, limit: int = 10
    ) -> list[GameStatRecord]:
        async with self._db.conn.execute(
            """
            SELECT user_id, game_type, wins, losses, draws,
                   current_streak, best_streak, best_score
            FROM game_stats
            WHERE game_type = ? AND wins > 0
            ORDER BY wins DESC, best_streak DESC, best_score DESC
            LIMIT ?
            """,
            (game_type, int(limit)),
        ) as cur:
            rows = await cur.fetchall()
        return [
            GameStatRecord(
                user_id=int(r["user_id"]),
                game_type=str(r["game_type"]),
                wins=int(r["wins"]),
                losses=int(r["losses"]),
                draws=int(r["draws"]),
                current_streak=int(r["current_streak"]),
                best_streak=int(r["best_streak"]),
                best_score=int(r["best_score"]),
            )
            for r in rows
        ]

    async def get_active_seasonal_event(self, now_iso: str) -> SeasonalEventRecord | None:
        async with self._db.conn.execute(
            """
            SELECT event_id, name, xp_multiplier, coin_multiplier, starts_at, ends_at, active
            FROM seasonal_events
            WHERE active = 1 AND starts_at <= ? AND ends_at >= ?
            ORDER BY ends_at DESC
            LIMIT 1
            """,
            (now_iso, now_iso),
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return None
        return SeasonalEventRecord(
            event_id=str(row["event_id"]),
            name=str(row["name"]),
            xp_multiplier=float(row["xp_multiplier"]),
            coin_multiplier=float(row["coin_multiplier"]),
            starts_at=str(row["starts_at"]),
            ends_at=str(row["ends_at"]),
            active=bool(row["active"]),
        )

    async def upsert_seasonal_event(
        self,
        *,
        event_id: str,
        name: str,
        xp_multiplier: float,
        coin_multiplier: float,
        starts_at: str,
        ends_at: str,
        active: bool = True,
    ) -> SeasonalEventRecord:
        async with self._db.transaction() as conn:
            await conn.execute(
                """
                INSERT INTO seasonal_events (
                    event_id, name, xp_multiplier, coin_multiplier, starts_at, ends_at, active
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(event_id) DO UPDATE SET
                    name = excluded.name,
                    xp_multiplier = excluded.xp_multiplier,
                    coin_multiplier = excluded.coin_multiplier,
                    starts_at = excluded.starts_at,
                    ends_at = excluded.ends_at,
                    active = excluded.active
                """,
                (
                    event_id,
                    name,
                    float(xp_multiplier),
                    float(coin_multiplier),
                    starts_at,
                    ends_at,
                    1 if active else 0,
                ),
            )
        return SeasonalEventRecord(
            event_id=event_id,
            name=name,
            xp_multiplier=float(xp_multiplier),
            coin_multiplier=float(coin_multiplier),
            starts_at=starts_at,
            ends_at=ends_at,
            active=active,
        )

    async def deactivate_all_seasonal_events(self) -> int:
        async with self._db.transaction() as conn:
            cur = await conn.execute(
                "UPDATE seasonal_events SET active = 0 WHERE active = 1"
            )
            return int(cur.rowcount or 0)

    async def log_raid_boss_in_tx(
        self,
        conn: Any,
        *,
        guild_id: int,
        channel_id: int,
        boss_name: str,
        max_hp: int,
        defeated: bool,
        participants_count: int,
    ) -> int:
        async with conn.execute(
            """
            INSERT INTO raid_boss_logs (
                guild_id, channel_id, boss_name, max_hp, defeated, participants_count
            )
            VALUES (?, ?, ?, ?, ?, ?)
            RETURNING id
            """,
            (
                int(guild_id),
                int(channel_id),
                boss_name,
                int(max_hp),
                1 if defeated else 0,
                int(participants_count),
            ),
        ) as cur:
            row = await cur.fetchone()
            assert row is not None
            return int(row["id"])
