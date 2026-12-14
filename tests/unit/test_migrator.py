from __future__ import annotations

from pathlib import Path

from kurumi.db.engine import Database
from kurumi.db.migrator import Migrator


async def test_migrator_is_idempotent(tmp_path: Path) -> None:
    db = Database(tmp_path / "migrate.db")
    await db.connect()
    try:
        migrator = Migrator(db)
        first = await migrator.apply_pending()
        assert first == [1, 2, 3, 4, 5, 6, 7]
        assert await migrator.get_current_version() == 7

        second = await migrator.apply_pending()
        assert second == []
        assert await migrator.get_current_version() == 7
    finally:
        await db.close()
