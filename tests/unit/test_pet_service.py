from __future__ import annotations

from datetime import UTC, datetime, timedelta

from kurumi.core.events import ReliableEventBus
from kurumi.core.locks import LockManager
from kurumi.data.loader import CatalogRegistry
from kurumi.db.engine import Database
from kurumi.db.repositories.economy_repo import EconomyRepository
from kurumi.db.repositories.pet_repo import PetRepository
from kurumi.db.repositories.user_repo import UserRepository
from kurumi.services.achievement_service import AchievementService
from kurumi.services.pet_service import PetService


async def test_pet_lifecycle_incubation_care_adventure_and_duel(
    db: Database,
    event_bus: ReliableEventBus,
) -> None:
    user_repo = UserRepository(db)
    econ_repo = EconomyRepository(db)
    pet_repo = PetRepository(db)
    catalogs = CatalogRegistry.load()
    locks = LockManager()

    ach_svc = AchievementService(db, user_repo, econ_repo, catalogs, event_bus)
    ach_svc.register_handlers()
    svc = PetService(db, pet_repo, econ_repo, catalogs, event_bus, locks)

    # Give user 1 and user 2 eggs + incubators + coins
    async with db.transaction() as conn:
        for uid in (1, 2):
            await econ_repo.add_item_in_tx(conn, uid, "ovo_basico", 1)
            await econ_repo.add_item_in_tx(conn, uid, "incubadora", 1)
            await econ_repo.credit_wallet_in_tx(conn, uid, 500, source="test")

    t0 = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
    await svc.start_incubation(1, "ovo_basico", channel_id=10, now=t0)
    await svc.start_incubation(2, "ovo_basico", channel_id=10, now=t0)

    # Hatch both eggs after 35 minutes
    hatched = await svc.finalize_due_incubations(now=t0 + timedelta(minutes=35))
    assert len(hatched) == 2

    await event_bus.dispatch_due_outbox()
    ach_ids = [a.achievement_id for a in await user_repo.get_achievements(1)]
    assert "first_pet" in ach_ids
    assert len(await pet_repo.get_bestiary(1)) == 1

    # Cozy care & training
    c1 = await svc.care_pet(1, "play", now=t0)
    assert c1.xp_gained == 25
    trained = await svc.train_pet(1, "ataque")
    assert trained.train_atk == 1

    # Cooperative group adventure (user 1 + user 2)
    exp_id = await svc.create_group_lobby(guild_id=100, channel_id=10, leader_id=1)
    cnt = await svc.join_group_lobby(exp_id, 2)
    assert cnt == 2
    await svc.start_group_adventure(exp_id, 1, now=t0)

    active1 = await pet_repo.get_active_pet(1)
    assert active1 is not None and active1.status == "adventure"

    summaries = await svc.finalize_due_expeditions(now=t0 + timedelta(minutes=50))
    assert len(summaries) == 1
    assert set(summaries[0].rewards_by_user.keys()) == {1, 2}

    active1_after = await pet_repo.get_active_pet(1)
    assert active1_after is not None and active1_after.status == "idle"

    # Friendly pet duel with 100-coin wager (total coins conserved!)
    before_total = (
        (await econ_repo.get_wallet(1)).wallet_balance
        + (await econ_repo.get_wallet(2)).wallet_balance
    )
    duel = await svc.duel_pets(1, 2, wager=100)
    assert duel.winner_id in {1, 2}
    after_total = (
        (await econ_repo.get_wallet(1)).wallet_balance
        + (await econ_repo.get_wallet(2)).wallet_balance
    )
    assert before_total == after_total
