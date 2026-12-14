from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from kurumi.db.interfaces import DatabaseProtocol


@dataclass(slots=True)
class PetRecord:
    id: int
    owner_id: int
    species_id: str
    nickname: str
    rarity: str
    is_shiny: bool
    is_active: bool
    level: int
    xp: int
    stars: int
    base_atk: int
    base_def: int
    base_hunt: int
    base_end: int
    train_atk: int
    train_def: int
    train_hunt: int
    train_end: int
    affection: int
    hunger: int
    energy: int
    status: str
    busy_until: str | None

    @property
    def total_atk(self) -> int:
        return self.base_atk + (self.level - 1) + self.train_atk

    @property
    def total_def(self) -> int:
        return self.base_def + (self.level - 1) + self.train_def

    @property
    def total_hunt(self) -> int:
        return self.base_hunt + (self.level - 1) + self.train_hunt

    @property
    def total_end(self) -> int:
        return self.base_end + (self.level - 1) + self.train_end

    @property
    def max_level(self) -> int:
        return 30 * (self.stars + 1)

    @property
    def unspent_train_points(self) -> int:
        total_available = 10 + (self.level - 1)
        spent = self.train_atk + self.train_def + self.train_hunt + self.train_end
        return max(0, total_available - spent)


@dataclass(slots=True)
class IncubationRecord:
    id: int
    user_id: int
    egg_item_id: str
    species_id: str
    rarity: str
    is_shiny: bool
    channel_id: int | None
    hatches_at: str
    status: str


@dataclass(slots=True)
class BestiaryEntry:
    user_id: int
    species_id: str
    times_hatched: int
    has_shiny: bool


@dataclass(slots=True)
class ExpeditionRecord:
    id: int
    guild_id: int
    channel_id: int
    message_id: int | None
    kind: str
    zone_id: str
    leader_id: int
    status: str
    completes_at: str | None


class PetRepository:
    """Dual SQLite + PostgreSQL repository for pets, incubations, bestiary, and expeditions."""

    def __init__(self, db: DatabaseProtocol) -> None:
        self._db = db

    @staticmethod
    async def _ensure_user_in_tx(conn: Any, user_id: int) -> None:
        await conn.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (int(user_id),))

    @staticmethod
    def _row_to_pet(r: Any) -> PetRecord:
        return PetRecord(
            id=int(r["id"]),
            owner_id=int(r["owner_id"]),
            species_id=str(r["species_id"]),
            nickname=str(r["nickname"]),
            rarity=str(r["rarity"]),
            is_shiny=bool(r["is_shiny"]),
            is_active=bool(r["is_active"]),
            level=int(r["level"]),
            xp=int(r["xp"]),
            stars=int(r["stars"]),
            base_atk=int(r["base_atk"]),
            base_def=int(r["base_def"]),
            base_hunt=int(r["base_hunt"]),
            base_end=int(r["base_end"]),
            train_atk=int(r["train_atk"]),
            train_def=int(r["train_def"]),
            train_hunt=int(r["train_hunt"]),
            train_end=int(r["train_end"]),
            affection=int(r["affection"]),
            hunger=int(r["hunger"]),
            energy=int(r["energy"]),
            status=str(r["status"]),
            busy_until=r["busy_until"],
        )

    _PET_COLS = (
        "id, owner_id, species_id, nickname, rarity, is_shiny, is_active, "
        "level, xp, stars, base_atk, base_def, base_hunt, base_end, "
        "train_atk, train_def, train_hunt, train_end, "
        "affection, hunger, energy, status, busy_until"
    )

    async def get_pet(self, pet_id: int) -> PetRecord | None:
        async with self._db.conn.execute(
            f"SELECT {self._PET_COLS} FROM user_pets WHERE id = ?", (int(pet_id),)
        ) as cur:
            r = await cur.fetchone()
        return self._row_to_pet(r) if r is not None else None

    async def get_active_pet(self, owner_id: int) -> PetRecord | None:
        async with self._db.conn.execute(
            f"SELECT {self._PET_COLS} FROM user_pets WHERE owner_id = ? AND is_active = 1 LIMIT 1",
            (int(owner_id),),
        ) as cur:
            r = await cur.fetchone()
        return self._row_to_pet(r) if r is not None else None

    async def list_pets(self, owner_id: int) -> list[PetRecord]:
        async with self._db.conn.execute(
            f"SELECT {self._PET_COLS} FROM user_pets WHERE owner_id = ? ORDER BY is_active DESC, id ASC",
            (int(owner_id),),
        ) as cur:
            rows = await cur.fetchall()
        return [self._row_to_pet(r) for r in rows]

    async def create_pet_in_tx(
        self,
        conn: Any,
        *,
        owner_id: int,
        species_id: str,
        rarity: str,
        is_shiny: bool,
        is_active: bool,
        base_atk: int,
        base_def: int,
        base_hunt: int,
        base_end: int,
    ) -> int:
        uid = int(owner_id)
        await self._ensure_user_in_tx(conn, uid)
        async with conn.execute(
            """
            INSERT INTO user_pets (
                owner_id, species_id, rarity, is_shiny, is_active,
                base_atk, base_def, base_hunt, base_end
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            RETURNING id
            """,
            (uid, species_id, rarity, int(is_shiny), int(is_active), base_atk, base_def, base_hunt, base_end),
        ) as cur:
            row = await cur.fetchone()
            assert row is not None
            return int(row[0])

    async def set_active_pet_in_tx(self, conn: Any, owner_id: int, pet_id: int) -> bool:
        uid, pid = int(owner_id), int(pet_id)
        await conn.execute(
            "UPDATE user_pets SET is_active = 0 WHERE owner_id = ? AND is_active = 1",
            (uid,),
        )
        cur = await conn.execute(
            "UPDATE user_pets SET is_active = 1 WHERE id = ? AND owner_id = ?",
            (pid, uid),
        )
        return cur.rowcount == 1

    async def rename_pet(self, owner_id: int, pet_id: int, nickname: str) -> bool:
        async with self._db.transaction() as conn:
            cur = await conn.execute(
                "UPDATE user_pets SET nickname = ? WHERE id = ? AND owner_id = ?",
                (nickname, int(pet_id), int(owner_id)),
            )
            return cur.rowcount == 1

    async def update_pet_care_in_tx(
        self,
        conn: Any,
        pet_id: int,
        *,
        level: int,
        xp: int,
        affection: int,
        hunger: int,
        energy: int,
        last_cared_at: str,
    ) -> None:
        await conn.execute(
            """
            UPDATE user_pets
            SET level = ?, xp = ?, affection = ?, hunger = ?, energy = ?, last_cared_at = ?
            WHERE id = ?
            """,
            (int(level), int(xp), int(affection), int(hunger), int(energy), last_cared_at, int(pet_id)),
        )

    async def add_train_point_in_tx(self, conn: Any, pet_id: int, stat_col: str) -> None:
        if stat_col not in {"train_atk", "train_def", "train_hunt", "train_end"}:
            raise ValueError(f"Invalid stat column: {stat_col}")
        await conn.execute(
            f"UPDATE user_pets SET {stat_col} = {stat_col} + 1 WHERE id = ?",
            (int(pet_id),),
        )

    async def increment_stars_in_tx(self, conn: Any, pet_id: int) -> None:
        await conn.execute(
            "UPDATE user_pets SET stars = stars + 1 WHERE id = ? AND stars < 5",
            (int(pet_id),),
        )

    async def set_pet_status_in_tx(
        self, conn: Any, pet_id: int, *, status: str, busy_until: str | None, energy_delta: int = 0
    ) -> None:
        await conn.execute(
            """
            UPDATE user_pets
            SET status = ?,
                busy_until = ?,
                energy = CASE
                    WHEN energy + ? < 0 THEN 0
                    WHEN energy + ? > 100 THEN 100
                    ELSE energy + ?
                END
            WHERE id = ?
            """,
            (status, busy_until, int(energy_delta), int(energy_delta), int(energy_delta), int(pet_id)),
        )

    # --- Incubations ---
    async def create_incubation_in_tx(
        self,
        conn: Any,
        *,
        user_id: int,
        egg_item_id: str,
        species_id: str,
        rarity: str,
        is_shiny: bool,
        channel_id: int | None,
        hatches_at: str,
    ) -> int:
        uid = int(user_id)
        await self._ensure_user_in_tx(conn, uid)
        async with conn.execute(
            """
            INSERT INTO pet_incubations (user_id, egg_item_id, species_id, rarity, is_shiny, channel_id, hatches_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            RETURNING id
            """,
            (uid, egg_item_id, species_id, rarity, int(is_shiny), channel_id, hatches_at),
        ) as cur:
            r = await cur.fetchone()
            assert r is not None
            return int(r[0])

    async def get_due_incubations(self, now_iso: str) -> list[IncubationRecord]:
        async with self._db.conn.execute(
            """
            SELECT id, user_id, egg_item_id, species_id, rarity, is_shiny, channel_id, hatches_at, status
            FROM pet_incubations
            WHERE status = 'incubating' AND hatches_at <= ?
            """,
            (now_iso,),
        ) as cur:
            rows = await cur.fetchall()
        return [
            IncubationRecord(
                id=int(r["id"]),
                user_id=int(r["user_id"]),
                egg_item_id=str(r["egg_item_id"]),
                species_id=str(r["species_id"]),
                rarity=str(r["rarity"]),
                is_shiny=bool(r["is_shiny"]),
                channel_id=r["channel_id"],
                hatches_at=str(r["hatches_at"]),
                status=str(r["status"]),
            )
            for r in rows
        ]

    async def mark_incubation_hatched_in_tx(self, conn: Any, incubation_id: int) -> bool:
        cur = await conn.execute(
            "UPDATE pet_incubations SET status = 'hatched' WHERE id = ? AND status = 'incubating'",
            (int(incubation_id),),
        )
        return cur.rowcount == 1

    # --- Bestiary ---
    async def upsert_bestiary_in_tx(
        self, conn: Any, *, user_id: int, species_id: str, is_shiny: bool
    ) -> int:
        uid = int(user_id)
        await self._ensure_user_in_tx(conn, uid)
        await conn.execute(
            """
            INSERT INTO user_bestiary (user_id, species_id, times_hatched, has_shiny)
            VALUES (?, ?, 1, ?)
            ON CONFLICT(user_id, species_id) DO UPDATE SET
                times_hatched = user_bestiary.times_hatched + 1,
                has_shiny = CASE WHEN excluded.has_shiny = 1 THEN 1 ELSE user_bestiary.has_shiny END
            """,
            (uid, species_id, int(is_shiny)),
        )
        async with conn.execute(
            "SELECT SUM(times_hatched) FROM user_bestiary WHERE user_id = ?", (uid,)
        ) as cur:
            r = await cur.fetchone()
            return int(r[0]) if r and r[0] is not None else 1

    async def get_bestiary(self, user_id: int) -> list[BestiaryEntry]:
        async with self._db.conn.execute(
            "SELECT user_id, species_id, times_hatched, has_shiny FROM user_bestiary WHERE user_id = ?",
            (int(user_id),),
        ) as cur:
            rows = await cur.fetchall()
        return [
            BestiaryEntry(
                user_id=int(r["user_id"]),
                species_id=str(r["species_id"]),
                times_hatched=int(r["times_hatched"]),
                has_shiny=bool(r["has_shiny"]),
            )
            for r in rows
        ]

    # --- Expeditions (Solo & Group) ---
    @staticmethod
    def _row_to_expedition(r: Any) -> ExpeditionRecord:
        return ExpeditionRecord(
            id=int(r["id"]),
            guild_id=int(r["guild_id"]),
            channel_id=int(r["channel_id"]),
            message_id=r["message_id"],
            kind=str(r["kind"]),
            zone_id=str(r["zone_id"]),
            leader_id=int(r["leader_id"]),
            status=str(r["status"]),
            completes_at=r["completes_at"],
        )

    async def create_expedition_in_tx(
        self,
        conn: Any,
        *,
        guild_id: int,
        channel_id: int,
        kind: str,
        zone_id: str,
        leader_id: int,
        status: str,
        completes_at: str | None,
    ) -> int:
        async with conn.execute(
            """
            INSERT INTO expeditions (guild_id, channel_id, kind, zone_id, leader_id, status, completes_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            RETURNING id
            """,
            (int(guild_id), int(channel_id), kind, zone_id, int(leader_id), status, completes_at),
        ) as cur:
            r = await cur.fetchone()
            assert r is not None
            return int(r[0])

    async def add_expedition_participant_in_tx(
        self, conn: Any, *, expedition_id: int, pet_id: int, user_id: int
    ) -> bool:
        cur = await conn.execute(
            """
            INSERT OR IGNORE INTO expedition_participants (expedition_id, pet_id, user_id)
            VALUES (?, ?, ?)
            """,
            (int(expedition_id), int(pet_id), int(user_id)),
        )
        return cur.rowcount > 0

    async def get_expedition(self, expedition_id: int) -> ExpeditionRecord | None:
        async with self._db.conn.execute(
            "SELECT id, guild_id, channel_id, message_id, kind, zone_id, leader_id, status, completes_at FROM expeditions WHERE id = ?",
            (int(expedition_id),),
        ) as cur:
            r = await cur.fetchone()
        return self._row_to_expedition(r) if r is not None else None

    async def get_expedition_participants(self, expedition_id: int) -> list[tuple[int, int]]:
        async with self._db.conn.execute(
            "SELECT pet_id, user_id FROM expedition_participants WHERE expedition_id = ?",
            (int(expedition_id),),
        ) as cur:
            rows = await cur.fetchall()
        return [(int(r["pet_id"]), int(r["user_id"])) for r in rows]

    async def start_expedition_in_tx(
        self, conn: Any, expedition_id: int, completes_at: str
    ) -> bool:
        cur = await conn.execute(
            "UPDATE expeditions SET status = 'running', completes_at = ? WHERE id = ? AND status = 'lobby'",
            (completes_at, int(expedition_id)),
        )
        return cur.rowcount == 1

    async def cancel_expedition_in_tx(self, conn: Any, expedition_id: int) -> bool:
        cur = await conn.execute(
            "UPDATE expeditions SET status = 'cancelled' WHERE id = ? AND status = 'lobby'",
            (int(expedition_id),),
        )
        return cur.rowcount == 1

    async def get_due_expeditions(self, now_iso: str) -> list[ExpeditionRecord]:
        async with self._db.conn.execute(
            """
            SELECT id, guild_id, channel_id, message_id, kind, zone_id, leader_id, status, completes_at
            FROM expeditions
            WHERE status = 'running' AND completes_at <= ?
            """,
            (now_iso,),
        ) as cur:
            rows = await cur.fetchall()
        return [self._row_to_expedition(r) for r in rows]

    async def complete_expedition_in_tx(self, conn: Any, expedition_id: int) -> bool:
        cur = await conn.execute(
            "UPDATE expeditions SET status = 'completed' WHERE id = ? AND status = 'running'",
            (int(expedition_id),),
        )
        return cur.rowcount == 1
