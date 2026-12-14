from __future__ import annotations

import random
from pathlib import Path

import pytest

from kurumi.core.errors import ValidationError
from kurumi.core.events import ReliableEventBus
from kurumi.core.locks import LockManager
from kurumi.data.loader import CatalogRegistry
from kurumi.db.engine import Database
from kurumi.db.migrator import Migrator
from kurumi.db.repositories.economy_repo import EconomyRepository
from kurumi.db.repositories.event_repo import EventOutboxRepository
from kurumi.db.repositories.game_repo import GameRepository
from kurumi.db.repositories.user_repo import UserRepository
from kurumi.services.achievement_service import AchievementService
from kurumi.services.game_service import (
    GameService,
    eight_ball,
    pick_choice,
    roll_dice,
    scramble_word,
)


async def _make_stack(
    tmp_path: Path,
    *,
    game_cd: float = 60.0,
    trivia_cd: float = 0.0,
) -> tuple[Database, GameRepository, EconomyRepository, UserRepository, ReliableEventBus, GameService]:
    db = Database(tmp_path / "games.db")
    await db.connect()
    await Migrator(db).apply_pending()
    catalogs = CatalogRegistry.load()
    event_repo = EventOutboxRepository(db)
    user_repo = UserRepository(db)
    econ_repo = EconomyRepository(db)
    game_repo = GameRepository(db)
    bus = ReliableEventBus(db, event_repo, base_backoff_seconds=0.0)
    locks = LockManager()

    ach = AchievementService(db, user_repo, econ_repo, catalogs, bus)
    ach.register_handlers()

    svc = GameService(
        db,
        game_repo,
        econ_repo,
        catalogs,
        bus,
        locks,
        game_reward_cooldown_seconds=game_cd,
        trivia_reward_cooldown_seconds=trivia_cd,
        rng=random.Random(42),
    )
    return db, game_repo, econ_repo, user_repo, bus, svc


def test_pure_fun_utilities() -> None:
    res = roll_dice("2d20+5", rng=random.Random(1))
    assert res.expression == "2d20+5"
    assert len(res.rolls) == 2
    assert res.total == sum(res.rolls) + 5

    single = roll_dice("d6", rng=random.Random(1))
    assert single.expression == "1d6"
    assert 1 <= single.total <= 6

    with pytest.raises(ValidationError):
        roll_dice("999d999")
    with pytest.raises(ValidationError):
        roll_dice("0d6")
    with pytest.raises(ValidationError):
        roll_dice("invalid")

    ans = eight_ball("vai chover?", rng=random.Random(1))
    assert ans == ans.lower()

    chosen, opts = pick_choice("pizza, sushi, ramen", rng=random.Random(1))
    assert chosen in opts
    assert len(opts) == 3

    scrambled = scramble_word("kurumi", rng=random.Random(1))
    assert sorted(scrambled) == sorted("kurumi")
    assert scrambled != "kurumi"


async def test_trivia_streak_and_achievement_unlock(tmp_path: Path) -> None:
    db, game_repo, econ_repo, user_repo, bus, svc = await _make_stack(tmp_path, trivia_cd=0.0)
    try:
        q = svc.pick_trivia_question("anime")
        assert q.category == "anime"
        assert len(q.options) == 4

        for expected_streak in range(1, 11):
            r = await svc.record_trivia_answer(101, correct=True)
            assert r.correct is True
            assert r.current_streak == expected_streak
            assert r.coins_awarded == 40 + min(60, expected_streak * 10)

        await bus.dispatch_due_outbox(limit=50)
        unlocked = {a.achievement_id for a in await user_repo.get_achievements(101)}
        assert "trivia_genius" in unlocked

        # Wrong answer resets current streak but keeps best_streak
        wrong = await svc.record_trivia_answer(101, correct=False)
        assert wrong.current_streak == 0
        assert wrong.coins_awarded == 0

        lb = await game_repo.get_game_leaderboard("trivia", limit=5)
        assert len(lb) == 1
        assert lb[0].user_id == 101
        assert lb[0].wins == 10
        assert lb[0].best_streak == 10

        wallet = await econ_repo.get_wallet(101)
        assert wallet.wallet_balance > 0
    finally:
        await db.close()


async def test_minigame_pvp_wager_and_anti_farm_cooldown(tmp_path: Path) -> None:
    db, _game_repo, econ_repo, user_repo, bus, svc = await _make_stack(tmp_path, game_cd=60.0)
    try:
        async with db.transaction() as conn:
            await econ_repo.credit_wallet_in_tx(conn, 1, 500, source="seed")
            await econ_repo.credit_wallet_in_tx(conn, 2, 500, source="seed")

        # 1st win: settles wager + awards bonus coins
        s1 = await svc.record_minigame_win(1, "tictactoe", loser_id=2, wager=200)
        assert s1.wager_won == 200
        assert s1.coins_awarded >= 60
        assert s1.on_reward_cooldown is False

        w1 = await econ_repo.get_wallet(1)
        w2 = await econ_repo.get_wallet(2)
        assert w2.wallet_balance == 300
        assert w1.wallet_balance == 500 + 200 + s1.coins_awarded

        # 2nd win immediately within 60s cooldown: wager still settles, bonus coins = 0
        s2 = await svc.record_minigame_win(1, "tictactoe", loser_id=2, wager=100)
        assert s2.wager_won == 100
        assert s2.coins_awarded == 0
        assert s2.on_reward_cooldown is True

        # 3 more wins across other minigames unlock minigame_champ (5 total wins)
        await svc.record_minigame_win(1, "rps")
        await svc.record_minigame_win(1, "hangman")
        await svc.record_minigame_win(1, "scramble")
        await bus.dispatch_due_outbox(limit=50)
        assert "minigame_champ" in {a.achievement_id for a in await user_repo.get_achievements(1)}
    finally:
        await db.close()


async def test_treasure_chest_and_raid_boss_with_seasonal_event(tmp_path: Path) -> None:
    db, _game_repo, econ_repo, user_repo, bus, svc = await _make_stack(tmp_path)
    try:
        ev = await svc.start_seasonal_event(
            name="festival lunar", duration_hours=12, xp_multiplier=2.0, coin_multiplier=2.0
        )
        assert ev.active is True
        active = await svc.get_active_seasonal_event()
        assert active is not None and active.coin_multiplier == 2.0

        # Treasure chest single-claim atomic guard
        reward = await svc.claim_treasure_chest(10, "drop_abc")
        assert reward.coins >= 300  # 150 * 2.0x
        assert reward.item_id is not None
        with pytest.raises(ValidationError):
            await svc.claim_treasure_chest(11, "drop_abc")

        # Raid Boss cooperative settlement
        settlement = await svc.settle_raid_boss(
            guild_id=999,
            channel_id=888,
            boss_name="golem de cristal carmesim",
            max_hp=320,
            damage_by_user={10: 200, 11: 120},
            defeated=True,
        )
        assert settlement.defeated is True
        assert len(settlement.payouts) == 2
        assert settlement.payouts[0].user_id == 10
        assert settlement.payouts[0].is_mvp is True
        assert settlement.payouts[0].coins > settlement.payouts[1].coins

        await bus.dispatch_due_outbox(limit=50)
        assert "boss_slayer" in {a.achievement_id for a in await user_repo.get_achievements(10)}
        assert "boss_slayer" in {a.achievement_id for a in await user_repo.get_achievements(11)}

        # Deactivate event
        assert await svc.stop_seasonal_events() == 1
        assert await svc.get_active_seasonal_event() is None
    finally:
        await db.close()
