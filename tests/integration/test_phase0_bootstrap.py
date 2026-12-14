from __future__ import annotations

from pathlib import Path

from kurumi.core.events import DomainEvent, ReliableEventBus
from kurumi.db.engine import Database
from kurumi.db.migrator import Migrator
from kurumi.db.repositories.event_repo import EventOutboxRepository
from kurumi.db.repositories.guild_repo import GuildSettingsRepository


async def test_phase0_end_to_end_bootstrap_and_recovery(tmp_path: Path) -> None:
    db_path = tmp_path / "kurumi_e2e.db"
    db = Database(db_path)
    await db.connect()
    try:
        migrator = Migrator(db)
        assert await migrator.apply_pending() == [1, 2, 3, 4, 5, 6, 7]

        guild_repo = GuildSettingsRepository(db)
        event_repo = EventOutboxRepository(db)
        bus = ReliableEventBus(db, event_repo, base_backoff_seconds=0.0)

        # 1. Verify Kira coexistence defaults
        cfg = await guild_repo.get(555)
        assert cfg.feature_welcome_enabled is False
        assert cfg.feature_farewell_enabled is False
        assert cfg.feature_chat_xp_enabled is True

        # 2. Enqueue durable event atomically and dispatch
        received: list[dict[str, object]] = []

        async def on_evt(evt: DomainEvent) -> None:
            received.append(evt.payload)

        bus.subscribe("test.progression", "audit_handler", on_evt)

        async with db.transaction() as conn:
            await bus.enqueue_in_tx(
                conn,
                DomainEvent(
                    event_type="test.progression",
                    idempotency_key="e2e:1",
                    payload={"xp": 100},
                ),
            )

        assert await bus.dispatch_due_outbox() == 1
        assert received == [{"xp": 100}]

        # 3. Verified online backup
        snap = await db.create_verified_backup(tmp_path / "backup.db", verify_exact_counts=True)
        assert snap.exists()
    finally:
        await db.close()
