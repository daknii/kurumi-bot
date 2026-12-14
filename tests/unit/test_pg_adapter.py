from __future__ import annotations

from kurumi.core.events import DomainEvent, ReliableEventBus
from kurumi.data.loader import CatalogRegistry
from kurumi.db.engine import Database
from kurumi.db.pg_engine import translate_sql_to_postgres
from kurumi.db.repositories.economy_repo import EconomyRepository
from kurumi.db.repositories.user_repo import UserRepository
from kurumi.services.achievement_service import AchievementService


def test_translate_sql_to_postgres() -> None:
    sql = "INSERT OR IGNORE INTO users (user_id, bio) VALUES (?, ?)"
    pg = translate_sql_to_postgres(sql)
    assert pg == "INSERT INTO users (user_id, bio) VALUES ($1, $2) ON CONFLICT DO NOTHING"

    sql2 = "UPDATE users SET bio = 'hello?', updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE user_id = ?"
    pg2 = translate_sql_to_postgres(sql2)
    assert "'hello?'" in pg2
    assert "WHERE user_id = $1" in pg2
    assert "to_char(NOW() AT TIME ZONE 'UTC'" in pg2


async def test_shared_badges_crud_and_kira_level_up_event(
    db: Database,
    event_bus: ReliableEventBus,
) -> None:
    user_repo = UserRepository(db)
    econ_repo = EconomyRepository(db)
    catalogs = CatalogRegistry.load()
    ach_svc = AchievementService(db, user_repo, econ_repo, catalogs, event_bus)
    ach_svc.register_handlers()

    created, total = await user_repo.add_badge(77, "  Fundador  ", 1)
    assert (created, total) == (True, 1)
    created_dup, total_dup = await user_repo.add_badge(77, "fundador", 1)
    assert (created_dup, total_dup) == (False, 1)

    badges = await user_repo.get_badges(77)
    assert [b.name for b in badges] == ["fundador"]
    assert await user_repo.remove_badge(77, "FUNDADOR") is True
    assert await user_repo.get_badges(77) == []

    # Simulate durable level_up event inserted by Kira's /dar-xp
    async with db.transaction() as conn:
        await event_bus.enqueue_in_tx(
            conn,
            DomainEvent(
                event_type="progression.level_up",
                idempotency_key="level_up:77:1",
                payload={"user_id": 77, "level": 1, "source": "kira_admin"},
            ),
        )
    await event_bus.dispatch_due_outbox()

    w = await econ_repo.get_wallet(77)
    # 100 level-up bonus + 150 first_level achievement reward = 250
    assert w.wallet_balance == 250
    unlocked = await user_repo.get_achievements(77)
    assert [a.achievement_id for a in unlocked] == ["first_level"]


async def test_postgres_connect_uses_neon_pooler_safe_options() -> None:
    from unittest.mock import AsyncMock, MagicMock, patch

    from kurumi.db.pg_engine import (
        DEFAULT_PG_MAX_INACTIVE_LIFETIME,
        DEFAULT_PG_STATEMENT_CACHE_SIZE,
        PostgresDatabase,
    )

    pg = PostgresDatabase("postgresql://user:pass@ep-cool-pooler.neon.tech/db")
    fake_pool = MagicMock()
    with patch("kurumi.db.pg_engine.asyncpg.create_pool", new=AsyncMock(return_value=fake_pool)) as create_pool:
        await pg.connect()

    create_pool.assert_awaited_once()
    assert create_pool.await_args is not None
    kwargs = create_pool.await_args.kwargs
    assert kwargs["min_size"] == 0
    assert kwargs["statement_cache_size"] == DEFAULT_PG_STATEMENT_CACHE_SIZE == 0
    assert kwargs["max_inactive_connection_lifetime"] == DEFAULT_PG_MAX_INACTIVE_LIFETIME == 240.0


async def test_pg_adapter_retries_once_on_dropped_connection() -> None:
    from unittest.mock import AsyncMock, MagicMock

    import asyncpg

    from kurumi.db.pg_engine import PgConnectionAdapter

    stale_conn = MagicMock()
    stale_conn.fetch = AsyncMock(side_effect=asyncpg.ConnectionDoesNotExistError("closed"))
    fresh_conn = MagicMock()
    fresh_conn.fetch = AsyncMock(return_value=[{"ok": 1}])

    def _ctx(conn: MagicMock) -> MagicMock:
        cm = MagicMock()
        cm.__aenter__ = AsyncMock(return_value=conn)
        cm.__aexit__ = AsyncMock(return_value=None)
        return cm

    pool = MagicMock()
    pool.acquire.side_effect = [_ctx(stale_conn), _ctx(fresh_conn)]

    adapter = PgConnectionAdapter(pool=pool)
    async with adapter.execute("SELECT 1 AS ok") as cur:
        row = await cur.fetchone()

    assert row == {"ok": 1}
    assert pool.acquire.call_count == 2


async def test_pg_transaction_retries_once_when_begin_fails_on_stale_connection() -> None:
    from unittest.mock import AsyncMock, MagicMock

    from kurumi.db.pg_engine import PostgresDatabase

    stale_tx = MagicMock()
    stale_tx.__aenter__ = AsyncMock(side_effect=ConnectionResetError("peer closed"))
    stale_tx.__aexit__ = AsyncMock(return_value=None)
    stale_conn = MagicMock()
    stale_conn.transaction.return_value = stale_tx

    fresh_tx = MagicMock()
    fresh_tx.__aenter__ = AsyncMock(return_value=None)
    fresh_tx.__aexit__ = AsyncMock(return_value=None)
    fresh_conn = MagicMock()
    fresh_conn.transaction.return_value = fresh_tx
    fresh_conn.fetch = AsyncMock(return_value=[{"val": 42}])

    def _ctx(conn: MagicMock) -> MagicMock:
        cm = MagicMock()
        cm.__aenter__ = AsyncMock(return_value=conn)
        cm.__aexit__ = AsyncMock(return_value=None)
        return cm

    pool = MagicMock()
    pool.acquire.side_effect = [_ctx(stale_conn), _ctx(fresh_conn)]

    pg = PostgresDatabase("postgresql://fake/db")
    pg._pool = pool

    async with pg.transaction() as conn, conn.execute("SELECT 42 AS val") as cur:
        row = await cur.fetchone()

    assert row == {"val": 42}
    assert pool.acquire.call_count == 2

