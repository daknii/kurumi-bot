from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from kurumi.core.errors import CooldownActiveError, PermissionDeniedError
from kurumi.core.events import ReliableEventBus
from kurumi.core.locks import LockManager
from kurumi.data.loader import CatalogRegistry
from kurumi.db.engine import Database
from kurumi.db.repositories.economy_repo import EconomyRepository
from kurumi.db.repositories.social_repo import SocialRepository
from kurumi.db.repositories.user_repo import UserRepository
from kurumi.services.achievement_service import AchievementService
from kurumi.services.social_service import SocialService


async def test_interactions_blocklist_and_charisma(
    db: Database,
    event_bus: ReliableEventBus,
) -> None:
    social_repo = SocialRepository(db)
    svc = SocialService(db, social_repo, event_bus, LockManager())

    res = await svc.perform_interaction(actor_id=1, target_id=2, action_type="hug")
    assert res.target_received == 1
    assert res.pair_count == 1

    # Blocklist prevents further interactions and charisma
    assert await social_repo.add_block(2, 1) is True
    with pytest.raises(PermissionDeniedError):
        await svc.perform_interaction(actor_id=1, target_id=2, action_type="pat")
    with pytest.raises(PermissionDeniedError):
        await svc.give_charisma(1, 2)

    assert await social_repo.remove_block(2, 1) is True
    t0 = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)
    c1 = await svc.give_charisma(1, 2, now=t0)
    assert c1.new_points == 1
    with pytest.raises(CooldownActiveError):
        await svc.give_charisma(1, 2, now=t0 + timedelta(hours=2))


async def test_marriage_love_tree_and_achievement(
    db: Database,
    event_bus: ReliableEventBus,
) -> None:
    social_repo = SocialRepository(db)
    user_repo = UserRepository(db)
    econ_repo = EconomyRepository(db)
    catalogs = CatalogRegistry.load()

    ach_svc = AchievementService(db, user_repo, econ_repo, catalogs, event_bus)
    ach_svc.register_handlers()
    svc = SocialService(db, social_repo, event_bus, LockManager())

    await svc.propose_marriage(10, 20)
    marriage = await svc.accept_marriage(10, 20)
    assert marriage.status == "married"

    await event_bus.dispatch_due_outbox()
    assert [a.achievement_id for a in await user_repo.get_achievements(10)] == ["married_life"]
    assert [a.achievement_id for a in await user_repo.get_achievements(20)] == ["married_life"]

    day1 = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
    w1 = await svc.water_love_tree(10, now=day1)
    assert w1.both_watered_today is False
    assert w1.tree.xp == 25

    w2 = await svc.water_love_tree(20, now=day1)
    assert w2.both_watered_today is True
    assert w2.tree.xp == 75

    # Deterministic ship
    s1 = svc.compute_ship(10, 20, "Kurumi", "Kira")
    s2 = svc.compute_ship(20, 10, "Kira", "Kurumi")
    assert s1.percent == s2.percent
    assert 0 <= s1.percent <= 100


async def test_marriage_proposal_reopen_and_expire(
    db: Database,
    event_bus: ReliableEventBus,
) -> None:
    social_repo = SocialRepository(db)
    svc = SocialService(db, social_repo, event_bus, LockManager())

    first_id = await svc.propose_marriage(10, 20)
    # Re-proposing while pending succeeds instead of deadlocking
    second_id = await svc.propose_marriage(10, 20)
    assert second_id == first_id

    # Expiring a pending proposal marks it declined and returns True once
    assert await svc.expire_marriage_proposal(10, 20) is True
    assert await svc.expire_marriage_proposal(10, 20) is False

    # Can propose and accept again after expiration
    await svc.propose_marriage(20, 10)
    marriage = await svc.accept_marriage(20, 10)
    assert marriage.status == "married"

