from __future__ import annotations

import random
import re
from contextlib import AsyncExitStack
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from kurumi.core.cache import BoundedTTLCache, CooldownManager
from kurumi.core.errors import ValidationError
from kurumi.core.events import DomainEvent, ReliableEventBus
from kurumi.core.locks import LockManager
from kurumi.data.loader import CatalogRegistry, TriviaQuestionDef
from kurumi.db.interfaces import DatabaseProtocol
from kurumi.db.repositories.economy_repo import EconomyRepository
from kurumi.db.repositories.game_repo import GameRepository, SeasonalEventRecord

_DICE_RE = re.compile(r"^\s*(\d*)[dD](\d+)\s*([+-]\s*\d+)?\s*$")

EIGHT_BALL_ANSWERS: tuple[str, ...] = (
    "com certeza absoluta.",
    "tudo indica que sim.",
    "sem dúvida alguma.",
    "pode apostar que sim.",
    "os astros estão a seu favor.",
    "sim, no momento certo.",
    "as chances são bem altas.",
    "parece promissor.",
    "sinal positivo!",
    "sim, confie no processo.",
    "hmm... pergunte novamente mais tarde.",
    "ainda está nebuloso, tente de novo.",
    "melhor não te contar agora.",
    "não consigo prever isso no momento.",
    "concentre-se e pergunte outra vez.",
    "não conte com isso.",
    "minha resposta é não.",
    "minhas fontes dizem que não.",
    "as perspectivas não são muito boas.",
    "muito duvidoso.",
)

WORD_BANK: tuple[str, ...] = (
    "kurumi",
    "sakura",
    "estrela",
    "galaxia",
    "dragao",
    "cristal",
    "floresta",
    "neblina",
    "tesouro",
    "castelo",
    "aventura",
    "batalha",
    "amizade",
    "destino",
    "feiticaria",
    "alquimia",
    "coragem",
    "eclipse",
    "horizonte",
    "labirinto",
    "planeta",
    "relampago",
    "santuario",
    "tempestade",
    "universo",
    "valquiria",
    "abismo",
    "aurora",
    "cometa",
    "esmeralda",
    "fenix",
    "grifo",
    "lenda",
    "misterio",
    "oceano",
    "portal",
    "reliquia",
    "serenidade",
    "trovao",
    "vulcao",
)

RAID_BOSS_CATALOG: tuple[tuple[str, int], ...] = (
    ("golem de cristal carmesim", 320),
    ("serpente do eclipse", 360),
    ("guardião das sombras", 400),
    ("dragão de névoa lunar", 450),
)


@dataclass(slots=True)
class DiceRollResult:
    expression: str
    rolls: list[int]
    modifier: int
    total: int


@dataclass(slots=True)
class TriviaAnswerResult:
    correct: bool
    coins_awarded: int
    total_wins: int
    current_streak: int
    on_reward_cooldown: bool
    event_name: str | None


@dataclass(slots=True)
class MinigameSettlement:
    winner_id: int
    loser_id: int | None
    game_type: str
    coins_awarded: int
    wager_won: int
    total_game_wins: int
    on_reward_cooldown: bool
    event_name: str | None


@dataclass(slots=True)
class TreasureChestReward:
    user_id: int
    coins: int
    item_id: str | None
    item_name: str | None
    event_name: str | None


@dataclass(slots=True)
class RaidBossPayout:
    user_id: int
    damage: int
    coins: int
    is_mvp: bool
    item_name: str | None


@dataclass(slots=True)
class RaidBossSettlement:
    log_id: int
    boss_name: str
    defeated: bool
    payouts: list[RaidBossPayout]
    event_name: str | None


def roll_dice(expr: str, *, rng: random.Random | None = None) -> DiceRollResult:
    """Parse and roll dice expressions like '2d20+5', 'd6', '4d8-2'."""
    match = _DICE_RE.match(expr)
    if not match:
        raise ValidationError("formato inválido. use algo como `1d20`, `2d6+3` ou `4d8-1`.")

    count_str, sides_str, mod_str = match.groups()
    count = int(count_str) if count_str else 1
    sides = int(sides_str)
    modifier = int(mod_str.replace(" ", "")) if mod_str else 0

    if count < 1 or count > 20:
        raise ValidationError("você pode rolar entre 1 e 20 dados por vez.")
    if sides < 2 or sides > 1000:
        raise ValidationError("cada dado deve ter entre 2 e 1000 lados.")
    if modifier < -10000 or modifier > 10000:
        raise ValidationError("modificador fora do limite permitido (-10000 a +10000).")

    r = rng or random
    rolls = [r.randint(1, sides) for _ in range(count)]
    total = sum(rolls) + modifier
    mod_part = f"+{modifier}" if modifier > 0 else (str(modifier) if modifier < 0 else "")
    return DiceRollResult(
        expression=f"{count}d{sides}{mod_part}",
        rolls=rolls,
        modifier=modifier,
        total=total,
    )


def eight_ball(question: str, *, rng: random.Random | None = None) -> str:
    if not question.strip():
        raise ValidationError("faça uma pergunta para consultar a bola 8.")
    r = rng or random
    return r.choice(EIGHT_BALL_ANSWERS)


def pick_choice(raw_options: str, *, rng: random.Random | None = None) -> tuple[str, list[str]]:
    parts = [p.strip() for p in re.split(r"[,;|]", raw_options) if p.strip()]
    if len(parts) < 2:
        raise ValidationError("informe pelo menos 2 opções separadas por vírgula (ex: `pizza, sushi`).")
    if len(parts) > 20:
        raise ValidationError("informe no máximo 20 opções por vez.")
    r = rng or random
    return r.choice(parts), parts


def scramble_word(word: str, *, rng: random.Random | None = None) -> str:
    r = rng or random
    chars = list(word)
    for _ in range(10):
        r.shuffle(chars)
        candidate = "".join(chars)
        if candidate != word:
            return candidate
    return "".join(reversed(word))


class GameService:
    """Domain service for Trivia, Minigames, Seasonal Events, Treasure Drops & Raid Bosses."""

    def __init__(
        self,
        db: DatabaseProtocol,
        game_repo: GameRepository,
        economy_repo: EconomyRepository,
        catalogs: CatalogRegistry,
        event_bus: ReliableEventBus,
        locks: LockManager,
        *,
        game_reward_cooldown_seconds: float = 60.0,
        trivia_reward_cooldown_seconds: float = 10.0,
        rng: random.Random | None = None,
    ) -> None:
        self._db = db
        self._game_repo = game_repo
        self._economy_repo = economy_repo
        self._catalogs = catalogs
        self._event_bus = event_bus
        self._locks = locks
        self._game_reward_cd: CooldownManager[tuple[int, str]] = CooldownManager(
            cooldown_seconds=game_reward_cooldown_seconds
        )
        self._trivia_reward_cd: CooldownManager[int] = CooldownManager(
            cooldown_seconds=trivia_reward_cooldown_seconds
        )
        self._claimed_drops: BoundedTTLCache[str, int] = BoundedTTLCache(
            maxsize=512, ttl_seconds=600.0
        )
        self._rng = rng or random.Random()

    async def get_active_seasonal_event(self) -> SeasonalEventRecord | None:
        now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        return await self._game_repo.get_active_seasonal_event(now_iso)

    async def start_seasonal_event(
        self,
        *,
        name: str,
        duration_hours: int,
        xp_multiplier: float = 1.5,
        coin_multiplier: float = 1.5,
    ) -> SeasonalEventRecord:
        clean_name = name.strip().lower()
        if not clean_name:
            raise ValidationError("informe um nome para o evento sazonal.")
        if duration_hours < 1 or duration_hours > 720:
            raise ValidationError("a duração do evento deve ser entre 1 e 720 horas.")
        if not (0.5 <= xp_multiplier <= 5.0) or not (0.5 <= coin_multiplier <= 5.0):
            raise ValidationError("os multiplicadores devem ficar entre 0.5x e 5.0x.")

        now = datetime.now(UTC)
        starts_at = now.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        ends_at = (now + timedelta(hours=duration_hours)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        event_id = f"event_{int(now.timestamp())}"
        await self._game_repo.deactivate_all_seasonal_events()
        return await self._game_repo.upsert_seasonal_event(
            event_id=event_id,
            name=clean_name,
            xp_multiplier=xp_multiplier,
            coin_multiplier=coin_multiplier,
            starts_at=starts_at,
            ends_at=ends_at,
            active=True,
        )

    async def stop_seasonal_events(self) -> int:
        return await self._game_repo.deactivate_all_seasonal_events()

    def pick_trivia_question(self, category: str | None = None) -> TriviaQuestionDef:
        pool = self._catalogs.trivia_by_category(category)
        if not pool:
            raise ValidationError("nenhuma pergunta encontrada para esta categoria.")
        return self._rng.choice(pool)

    def pick_word(self) -> str:
        return self._rng.choice(WORD_BANK)

    def pick_raid_boss(self) -> tuple[str, int]:
        return self._rng.choice(RAID_BOSS_CATALOG)

    async def record_trivia_answer(
        self, user_id: int, *, correct: bool
    ) -> TriviaAnswerResult:
        uid = int(user_id)
        event = await self.get_active_seasonal_event()
        coin_mult = event.coin_multiplier if event is not None else 1.0
        event_name = event.name if event is not None else None

        async with self._locks.acquire(f"user:{uid}"), self._db.transaction() as conn:
            if not correct:
                total_wins, streak = await self._game_repo.record_game_result_in_tx(
                    conn, uid, "trivia", "loss"
                )
                return TriviaAnswerResult(
                    correct=False,
                    coins_awarded=0,
                    total_wins=total_wins,
                    current_streak=streak,
                    on_reward_cooldown=False,
                    event_name=event_name,
                )

            total_wins, streak = await self._game_repo.record_game_result_in_tx(
                conn, uid, "trivia", "win"
            )
            on_cd = self._trivia_reward_cd.check_and_trigger(uid) > 0.0
            coins_awarded = 0
            if not on_cd:
                base_coins = 40 + min(60, streak * 10)
                coins_awarded = max(1, round(base_coins * coin_mult))
                await self._economy_repo.credit_wallet_in_tx(
                    conn,
                    uid,
                    coins_awarded,
                    source="trivia_win",
                    reference_id=f"trivia:{uid}:{total_wins}",
                )

            await self._event_bus.enqueue_in_tx(
                conn,
                DomainEvent(
                    event_type="game.trivia_correct",
                    payload={
                        "user_id": uid,
                        "total_wins": total_wins,
                        "streak": streak,
                        "coins": coins_awarded,
                    },
                    idempotency_key=f"trivia:{uid}:{total_wins}",
                ),
            )

        return TriviaAnswerResult(
            correct=True,
            coins_awarded=coins_awarded,
            total_wins=total_wins,
            current_streak=streak,
            on_reward_cooldown=on_cd,
            event_name=event_name,
        )

    async def record_minigame_win(
        self,
        winner_id: int,
        game_type: str,
        *,
        loser_id: int | None = None,
        wager: int = 0,
        score: int = 0,
    ) -> MinigameSettlement:
        win_uid = int(winner_id)
        lose_uid = int(loser_id) if loser_id is not None else None
        if wager < 0 or wager > 50_000:
            raise ValidationError("a aposta deve ficar entre 0 e 50.000 moedas.")
        if wager > 0 and (lose_uid is None or lose_uid == win_uid):
            raise ValidationError("apostas só são válidas contra outro membro.")

        event = await self.get_active_seasonal_event()
        coin_mult = event.coin_multiplier if event is not None else 1.0
        event_name = event.name if event is not None else None

        lock_ids = sorted({win_uid, lose_uid} if lose_uid is not None else {win_uid})
        async with AsyncExitStack() as stack:
            for uid in lock_ids:
                await stack.enter_async_context(self._locks.acquire(f"user:{uid}"))

            async with self._db.transaction() as conn:
                wager_won = 0
                if wager > 0 and lose_uid is not None:
                    await self._economy_repo.debit_wallet_in_tx(
                        conn,
                        lose_uid,
                        wager,
                        source="minigame_wager",
                        reference_id=f"{game_type}:{win_uid}",
                    )
                    await self._economy_repo.credit_wallet_in_tx(
                        conn,
                        win_uid,
                        wager,
                        source="minigame_wager",
                        reference_id=f"{game_type}:{lose_uid}",
                    )
                    wager_won = wager

                game_wins, _ = await self._game_repo.record_game_result_in_tx(
                    conn, win_uid, game_type, "win", score=score
                )
                if lose_uid is not None and lose_uid != win_uid:
                    await self._game_repo.record_game_result_in_tx(
                        conn, lose_uid, game_type, "loss"
                    )

                total_minigame_wins = await self._game_repo.get_total_minigame_wins_in_tx(
                    conn, win_uid
                )

                on_cd = self._game_reward_cd.check_and_trigger((win_uid, game_type)) > 0.0
                coins_awarded = 0
                if not on_cd:
                    base_coins = self._rng.randint(60, 120)
                    coins_awarded = max(1, round(base_coins * coin_mult))
                    await self._economy_repo.credit_wallet_in_tx(
                        conn,
                        win_uid,
                        coins_awarded,
                        source=f"minigame_{game_type}",
                        reference_id=f"game:{game_type}:{win_uid}:{game_wins}",
                    )

                await self._event_bus.enqueue_in_tx(
                    conn,
                    DomainEvent(
                        event_type="game.won",
                        payload={
                            "user_id": win_uid,
                            "game_type": game_type,
                            "total_wins": total_minigame_wins,
                            "game_wins": game_wins,
                            "score": score,
                        },
                        idempotency_key=f"game_won:{win_uid}:{game_type}:{game_wins}",
                    ),
                )

        return MinigameSettlement(
            winner_id=win_uid,
            loser_id=lose_uid,
            game_type=game_type,
            coins_awarded=coins_awarded,
            wager_won=wager_won,
            total_game_wins=game_wins,
            on_reward_cooldown=on_cd,
            event_name=event_name,
        )

    async def record_minigame_draw(
        self, player_a: int, player_b: int | None, game_type: str
    ) -> None:
        ids = sorted({int(player_a), int(player_b)} if player_b is not None else {int(player_a)})
        async with AsyncExitStack() as stack:
            for uid in ids:
                await stack.enter_async_context(self._locks.acquire(f"user:{uid}"))
            async with self._db.transaction() as conn:
                for uid in ids:
                    await self._game_repo.record_game_result_in_tx(conn, uid, game_type, "draw")

    async def record_minigame_loss(
        self, user_id: int, game_type: str, *, score: int = 0
    ) -> None:
        uid = int(user_id)
        async with self._locks.acquire(f"user:{uid}"), self._db.transaction() as conn:
            await self._game_repo.record_game_result_in_tx(
                conn, uid, game_type, "loss", score=score
            )

    async def claim_treasure_chest(
        self, user_id: int, drop_id: str
    ) -> TreasureChestReward:
        uid = int(user_id)
        event = await self.get_active_seasonal_event()
        coin_mult = event.coin_multiplier if event is not None else 1.0
        event_name = event.name if event is not None else None

        async with self._locks.acquire(f"drop:{drop_id}"):
            if self._claimed_drops.get(drop_id) is not None:
                raise ValidationError("este baú já foi resgatado por outro membro!")
            self._claimed_drops.set(drop_id, uid)

        materials = [i for i in self._catalogs.items.values() if i.category == "material"]
        picked_mat = self._rng.choice(materials) if materials else None
        coins = max(1, round(self._rng.randint(150, 400) * coin_mult))

        async with self._locks.acquire(f"user:{uid}"), self._db.transaction() as conn:
            await self._economy_repo.credit_wallet_in_tx(
                conn,
                uid,
                coins,
                source="treasure_chest",
                reference_id=drop_id,
            )
            if picked_mat is not None:
                await self._economy_repo.add_item_in_tx(
                    conn, uid, picked_mat.item_id, 1
                )

        return TreasureChestReward(
            user_id=uid,
            coins=coins,
            item_id=picked_mat.item_id if picked_mat else None,
            item_name=picked_mat.name if picked_mat else None,
            event_name=event_name,
        )

    async def settle_raid_boss(
        self,
        *,
        guild_id: int,
        channel_id: int,
        boss_name: str,
        max_hp: int,
        damage_by_user: dict[int, int],
        defeated: bool,
    ) -> RaidBossSettlement:
        clean_damage = {int(uid): int(dmg) for uid, dmg in damage_by_user.items() if dmg > 0}
        event = await self.get_active_seasonal_event()
        coin_mult = event.coin_multiplier if event is not None else 1.0
        event_name = event.name if event is not None else None

        sorted_uids = sorted(clean_damage.keys())
        materials = [i for i in self._catalogs.items.values() if i.category == "material"]
        ranked = sorted(clean_damage.items(), key=lambda kv: (-kv[1], kv[0]))
        top_uid = ranked[0][0] if ranked else None
        top3_uids = {uid for uid, _ in ranked[:3]}
        total_damage = max(1, sum(clean_damage.values()))

        payouts: list[RaidBossPayout] = []
        async with AsyncExitStack() as stack:
            for uid in sorted_uids:
                await stack.enter_async_context(self._locks.acquire(f"user:{uid}"))

            async with self._db.transaction() as conn:
                log_id = await self._game_repo.log_raid_boss_in_tx(
                    conn,
                    guild_id=guild_id,
                    channel_id=channel_id,
                    boss_name=boss_name,
                    max_hp=max_hp,
                    defeated=defeated,
                    participants_count=len(clean_damage),
                )

                if defeated and clean_damage:
                    for uid, dmg in ranked:
                        share = dmg / total_damage
                        is_mvp = uid == top_uid
                        base_coins = 120 + round(330 * share) + (150 if is_mvp else 0)
                        coins = max(1, round(base_coins * coin_mult))

                        await self._economy_repo.credit_wallet_in_tx(
                            conn,
                            uid,
                            coins,
                            source="raid_boss",
                            reference_id=f"boss:{log_id}",
                        )

                        item_name: str | None = None
                        if uid in top3_uids and materials:
                            mat = self._rng.choice(materials)
                            await self._economy_repo.add_item_in_tx(
                                conn, uid, mat.item_id, 1
                            )
                            item_name = mat.name

                        await self._event_bus.enqueue_in_tx(
                            conn,
                            DomainEvent(
                                event_type="event.boss_defeated",
                                payload={
                                    "user_id": uid,
                                    "boss_name": boss_name,
                                    "damage": dmg,
                                    "participations": 1,
                                    "is_mvp": is_mvp,
                                },
                                idempotency_key=f"boss:{log_id}:{uid}",
                            ),
                        )
                        payouts.append(
                            RaidBossPayout(
                                user_id=uid,
                                damage=dmg,
                                coins=coins,
                                is_mvp=is_mvp,
                                item_name=item_name,
                            )
                        )

        return RaidBossSettlement(
            log_id=log_id,
            boss_name=boss_name,
            defeated=defeated,
            payouts=payouts,
            event_name=event_name,
        )
