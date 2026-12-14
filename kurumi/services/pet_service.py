from __future__ import annotations

import random
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from kurumi.core.errors import (
    ConflictError,
    ResourceNotFoundError,
    ValidationError,
)
from kurumi.core.events import DomainEvent, EventBusProtocol
from kurumi.core.locks import LockManager
from kurumi.data.loader import CatalogRegistry, PetSpeciesDef
from kurumi.db.interfaces import DatabaseProtocol
from kurumi.db.repositories.economy_repo import EconomyRepository
from kurumi.db.repositories.pet_repo import (
    ExpeditionRecord,
    PetRecord,
    PetRepository,
)

INCUBATION_MINUTES = 30
SOLO_EXPLORE_MINUTES = 20
GROUP_ADVENTURE_MINUTES = 45
SHINY_CHANCE = 0.05
MAX_GROUP_PETS = 6

_RARITY_WEIGHTS_BASIC = {"common": 55, "uncommon": 33, "rare": 12}
_RARITY_WEIGHTS_MYSTIC = {"rare": 50, "epic": 35, "legendary": 15}
_EXPEDITION_LOOT_POOL = [
    "minerio_ferro",
    "cristal_bruto",
    "minerio_ouro",
    "carpa_dourada",
    "perola_agua",
    "erva_lunar",
    "flor_sakura",
]


@dataclass(slots=True)
class HatchedPetResult:
    user_id: int
    pet_id: int
    species: PetSpeciesDef
    is_shiny: bool
    channel_id: int | None


@dataclass(slots=True)
class PetCareResult:
    pet: PetRecord
    action: str
    xp_gained: int
    leveled_up: bool


@dataclass(slots=True)
class ExpeditionRewardSummary:
    expedition: ExpeditionRecord
    rewards_by_user: dict[int, tuple[int, str, int]]  # user_id -> (coins, item_id, qty)


@dataclass(slots=True)
class DuelResult:
    winner_id: int
    loser_id: int
    winner_pet_name: str
    loser_pet_name: str
    wager: int
    rounds_summary: str


class PetService:
    """Cozy companion system: incubation, bestiary, care, training, star ascension, solo/group expeditions, and duels."""

    def __init__(
        self,
        db: DatabaseProtocol,
        pet_repo: PetRepository,
        economy_repo: EconomyRepository,
        catalogs: CatalogRegistry,
        event_bus: EventBusProtocol,
        locks: LockManager,
    ) -> None:
        self._db = db
        self._repo = pet_repo
        self._economy_repo = economy_repo
        self._catalogs = catalogs
        self._event_bus = event_bus
        self._locks = locks

    def species_display(self, pet: PetRecord) -> str:
        sp = self._catalogs.pets.get(pet.species_id)
        base = pet.nickname.strip() or (sp.name if sp else pet.species_id)
        emoji = sp.emoji if sp else "🐾"
        shiny = " ✨" if pet.is_shiny else ""
        return f"{emoji} {base}{shiny}"

    def _roll_species(self, egg_item_id: str) -> tuple[PetSpeciesDef, bool]:
        pool_name = "mystic" if egg_item_id == "ovo_mistico" else "basic"
        weights_map = _RARITY_WEIGHTS_MYSTIC if pool_name == "mystic" else _RARITY_WEIGHTS_BASIC
        candidates = [
            sp
            for sp in self._catalogs.pets.values()
            if sp.egg_pool in (pool_name, "both") and sp.rarity in weights_map
        ]
        if not candidates:
            candidates = list(self._catalogs.pets.values())
        weights = [weights_map.get(sp.rarity, 10) for sp in candidates]
        chosen = random.choices(candidates, weights=weights, k=1)[0]
        is_shiny = random.random() < SHINY_CHANCE
        return chosen, is_shiny

    # --- Incubation & Hatching ---
    async def start_incubation(
        self,
        user_id: int,
        egg_item_id: str,
        *,
        channel_id: int | None = None,
        now: datetime | None = None,
    ) -> tuple[int, str]:
        egg_key = egg_item_id.strip().lower()
        if egg_key not in {"ovo_basico", "ovo_mistico"}:
            raise ValidationError("informe `ovo_basico` ou `ovo_mistico`.")

        uid = int(user_id)
        species, is_shiny = self._roll_species(egg_key)
        hatches_at = (
            (now or datetime.now(UTC)) + timedelta(minutes=INCUBATION_MINUTES)
        ).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

        async with self._locks.acquire(f"user:{uid}"), self._db.transaction() as conn:
            if not await self._economy_repo.consume_item_in_tx(conn, uid, egg_key, 1):
                raise ResourceNotFoundError(f"você não possui `{egg_key}` no inventário.")
            if not await self._economy_repo.consume_item_in_tx(conn, uid, "incubadora", 1):
                raise ResourceNotFoundError("você precisa de 1x `incubadora` (compre na `/loja`).")
            inc_id = await self._repo.create_incubation_in_tx(
                conn,
                user_id=uid,
                egg_item_id=egg_key,
                species_id=species.species_id,
                rarity=species.rarity,
                is_shiny=is_shiny,
                channel_id=channel_id,
                hatches_at=hatches_at,
            )
        return inc_id, hatches_at

    async def finalize_due_incubations(
        self, *, now: datetime | None = None
    ) -> list[HatchedPetResult]:
        now_iso = (now or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        due = await self._repo.get_due_incubations(now_iso)
        results: list[HatchedPetResult] = []

        for inc in due:
            sp = self._catalogs.pets.get(inc.species_id)
            if sp is None:
                continue
            existing_active = await self._repo.get_active_pet(inc.user_id)
            make_active = existing_active is None

            # Slight RNG stat variance (+0..+3)
            b_atk = sp.base_atk + random.randint(0, 3)
            b_def = sp.base_def + random.randint(0, 3)
            b_hunt = sp.base_hunt + random.randint(0, 3)
            b_end = sp.base_end + random.randint(0, 3)

            async with self._locks.acquire(f"user:{inc.user_id}"), self._db.transaction() as conn:
                if not await self._repo.mark_incubation_hatched_in_tx(conn, inc.id):
                    continue
                pet_id = await self._repo.create_pet_in_tx(
                    conn,
                    owner_id=inc.user_id,
                    species_id=sp.species_id,
                    rarity=sp.rarity,
                    is_shiny=inc.is_shiny,
                    is_active=make_active,
                    base_atk=b_atk,
                    base_def=b_def,
                    base_hunt=b_hunt,
                    base_end=b_end,
                )
                total_hatched = await self._repo.upsert_bestiary_in_tx(
                    conn, user_id=inc.user_id, species_id=sp.species_id, is_shiny=inc.is_shiny
                )
                await self._event_bus.enqueue_in_tx(
                    conn,
                    DomainEvent(
                        event_type="pet.hatched",
                        idempotency_key=f"pet_hatched:{inc.id}",
                        payload={
                            "user_id": inc.user_id,
                            "pet_id": pet_id,
                            "species_id": sp.species_id,
                            "total_hatched": total_hatched,
                            "is_legendary": 1 if sp.rarity == "legendary" else 0,
                            "is_shiny": 1 if inc.is_shiny else 0,
                        },
                        durable=True,
                    ),
                )

            results.append(
                HatchedPetResult(
                    user_id=inc.user_id,
                    pet_id=pet_id,
                    species=sp,
                    is_shiny=inc.is_shiny,
                    channel_id=inc.channel_id,
                )
            )
        return results

    # --- Active Pet Management, Care, Training, Ascension ---
    async def set_active_pet(self, owner_id: int, pet_id: int) -> PetRecord:
        uid = int(owner_id)
        async with self._locks.acquire(f"user:{uid}"), self._db.transaction() as conn:
            ok = await self._repo.set_active_pet_in_tx(conn, uid, pet_id)
            if not ok:
                raise ResourceNotFoundError(f"pet `#{pet_id}` não encontrado na sua coleção.")
        pet = await self._repo.get_pet(pet_id)
        assert pet is not None
        return pet

    async def care_pet(
        self, owner_id: int, action: str, *, now: datetime | None = None
    ) -> PetCareResult:
        if action not in {"feed", "play", "rest"}:
            raise ValidationError("ação de cuidado inválida.")

        uid = int(owner_id)
        now_iso = (now or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

        async with self._locks.acquire(f"user:{uid}"), self._db.transaction() as conn:
            pet = await self._repo.get_active_pet(uid)
            if pet is None:
                raise ResourceNotFoundError("você não tem um pet ativo. choque um ovo com `/ovo incubar`!")
            if pet.status != "idle":
                raise ConflictError("seu pet está em uma expedição no momento.")

            aff, hun, eng = pet.affection, pet.hunger, pet.energy
            xp_gain = 20
            if action == "feed":
                used_treat = await self._economy_repo.consume_item_in_tx(conn, uid, "petisco_pet", 1)
                hun = min(100, hun + (45 if used_treat else 25))
                xp_gain = 40 if used_treat else 20
            elif action == "play":
                if eng < 15:
                    raise ValidationError("seu pet está cansado! use **descansar** primeiro.")
                aff = min(100, aff + 25)
                eng = max(0, eng - 15)
                xp_gain = 25
            else:  # rest
                eng = min(100, eng + 40)
                xp_gain = 10

            new_xp = pet.xp + xp_gain
            new_lvl = pet.level
            leveled_up = False
            while new_lvl < pet.max_level and new_xp >= 60 * new_lvl:
                new_xp -= 60 * new_lvl
                new_lvl += 1
                leveled_up = True

            await self._repo.update_pet_care_in_tx(
                conn,
                pet.id,
                level=new_lvl,
                xp=new_xp,
                affection=aff,
                hunger=hun,
                energy=eng,
                last_cared_at=now_iso,
            )
            await self._event_bus.enqueue_in_tx(
                conn,
                DomainEvent(
                    event_type="pet.cared",
                    idempotency_key=f"pet_care:{uid}:{uuid.uuid4().hex[:10]}",
                    payload={"user_id": uid, "pet_id": pet.id, "action": action},
                    durable=True,
                ),
            )
            if leveled_up:
                await self._event_bus.enqueue_in_tx(
                    conn,
                    DomainEvent(
                        event_type="pet.leveled_up",
                        idempotency_key=f"pet_lvl:{pet.id}:{new_lvl}",
                        payload={"user_id": uid, "pet_id": pet.id, "level": new_lvl},
                        durable=True,
                    ),
                )

        updated = await self._repo.get_pet(pet.id)
        assert updated is not None
        return PetCareResult(pet=updated, action=action, xp_gained=xp_gain, leveled_up=leveled_up)

    async def train_pet(self, owner_id: int, stat: str) -> PetRecord:
        col_map = {
            "ataque": "train_atk",
            "defesa": "train_def",
            "caca": "train_hunt",
            "resistencia": "train_end",
        }
        col = col_map.get(stat.strip().lower())
        if col is None:
            raise ValidationError("atributo inválido. use: `ataque`, `defesa`, `caca` ou `resistencia`.")

        uid = int(owner_id)
        async with self._locks.acquire(f"user:{uid}"), self._db.transaction() as conn:
            pet = await self._repo.get_active_pet(uid)
            if pet is None:
                raise ResourceNotFoundError("você não tem um pet ativo.")
            if pet.unspent_train_points <= 0:
                raise ValidationError("seu pet não tem pontos de treino disponíveis. suba de nível para ganhar mais!")
            await self._repo.add_train_point_in_tx(conn, pet.id, col)

        updated = await self._repo.get_pet(pet.id)
        assert updated is not None
        return updated

    async def ascend_pet(self, owner_id: int) -> PetRecord:
        uid = int(owner_id)
        async with self._locks.acquire(f"user:{uid}"), self._db.transaction() as conn:
            pet = await self._repo.get_active_pet(uid)
            if pet is None:
                raise ResourceNotFoundError("você não tem um pet ativo.")
            if pet.stars >= 5:
                raise ConflictError("seu pet já atingiu o máximo de 5 estrelas!")
            if pet.level < pet.max_level:
                raise ValidationError(
                    f"seu pet precisa atingir o nível `{pet.max_level}` antes de ascender."
                )
            if not await self._economy_repo.consume_item_in_tx(conn, uid, "estrela_ascensao", 1):
                raise ResourceNotFoundError(
                    "você precisa de 1x `estrela_ascensao` (forje em `/craft`)."
                )
            await self._repo.increment_stars_in_tx(conn, pet.id)

        updated = await self._repo.get_pet(pet.id)
        assert updated is not None
        return updated

    # --- Solo Exploration & Group Adventures ---
    async def start_solo_exploration(
        self,
        *,
        guild_id: int,
        channel_id: int,
        user_id: int,
        zone_id: str = "floresta_mistica",
        now: datetime | None = None,
    ) -> tuple[int, str]:
        uid = int(user_id)
        completes_at = (
            (now or datetime.now(UTC)) + timedelta(minutes=SOLO_EXPLORE_MINUTES)
        ).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

        async with self._locks.acquire(f"user:{uid}"), self._db.transaction() as conn:
            pet = await self._repo.get_active_pet(uid)
            if pet is None:
                raise ResourceNotFoundError("você não tem um pet ativo.")
            if pet.status != "idle":
                raise ConflictError("seu pet já está em uma expedição.")
            if pet.energy < 20:
                raise ValidationError("seu pet está sem energia! use **descansar** em `/pet ver`.")

            exp_id = await self._repo.create_expedition_in_tx(
                conn,
                guild_id=guild_id,
                channel_id=channel_id,
                kind="solo",
                zone_id=zone_id,
                leader_id=uid,
                status="running",
                completes_at=completes_at,
            )
            await self._repo.add_expedition_participant_in_tx(
                conn, expedition_id=exp_id, pet_id=pet.id, user_id=uid
            )
            await self._repo.set_pet_status_in_tx(
                conn, pet.id, status="exploring", busy_until=completes_at, energy_delta=-20
            )
        return exp_id, completes_at

    async def create_group_lobby(
        self, *, guild_id: int, channel_id: int, leader_id: int, zone_id: str = "ruinas_carmesim"
    ) -> int:
        uid = int(leader_id)
        async with self._locks.acquire(f"user:{uid}"), self._db.transaction() as conn:
            pet = await self._repo.get_active_pet(uid)
            if pet is None:
                raise ResourceNotFoundError("você precisa de um pet ativo para abrir um lobby.")
            if pet.status != "idle":
                raise ConflictError("seu pet ativo já está em uma expedição.")
            exp_id = await self._repo.create_expedition_in_tx(
                conn,
                guild_id=guild_id,
                channel_id=channel_id,
                kind="group",
                zone_id=zone_id,
                leader_id=uid,
                status="lobby",
                completes_at=None,
            )
            await self._repo.add_expedition_participant_in_tx(
                conn, expedition_id=exp_id, pet_id=pet.id, user_id=uid
            )
        return exp_id

    async def join_group_lobby(self, expedition_id: int, user_id: int) -> int:
        uid = int(user_id)
        exp = await self._repo.get_expedition(expedition_id)
        if exp is None or exp.status != "lobby":
            raise ConflictError("este lobby de aventura não está mais aberto.")

        participants = await self._repo.get_expedition_participants(expedition_id)
        if len(participants) >= MAX_GROUP_PETS:
            raise ConflictError("o lobby já atingiu o limite máximo de pets.")
        if any(u == uid for _, u in participants):
            raise ConflictError("você já entrou neste lobby!")

        async with self._locks.acquire(f"user:{uid}"), self._db.transaction() as conn:
            pet = await self._repo.get_active_pet(uid)
            if pet is None:
                raise ResourceNotFoundError("você precisa de um pet ativo para entrar na aventura.")
            if pet.status != "idle":
                raise ConflictError("seu pet ativo já está ocupado em outra expedição.")
            await self._repo.add_expedition_participant_in_tx(
                conn, expedition_id=expedition_id, pet_id=pet.id, user_id=uid
            )
        return len(participants) + 1

    async def start_group_adventure(
        self, expedition_id: int, leader_id: int, *, now: datetime | None = None
    ) -> str:
        exp = await self._repo.get_expedition(expedition_id)
        if exp is None or exp.status != "lobby":
            raise ConflictError("este lobby não está disponível.")
        if exp.leader_id != int(leader_id):
            raise ValidationError("apenas o líder do lobby pode iniciar a aventura.")

        participants = await self._repo.get_expedition_participants(expedition_id)
        if len(participants) < 2:
            raise ValidationError("são necessários pelo menos `2` membros para iniciar uma aventura em grupo!")

        completes_at = (
            (now or datetime.now(UTC)) + timedelta(minutes=GROUP_ADVENTURE_MINUTES)
        ).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

        async with self._db.transaction() as conn:
            if not await self._repo.start_expedition_in_tx(conn, expedition_id, completes_at):
                raise ConflictError("não foi possível iniciar a aventura.")
            for pet_id, _ in participants:
                await self._repo.set_pet_status_in_tx(
                    conn, pet_id, status="adventure", busy_until=completes_at, energy_delta=-25
                )
        return completes_at

    async def finalize_due_expeditions(
        self, *, now: datetime | None = None
    ) -> list[ExpeditionRewardSummary]:
        now_iso = (now or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        due = await self._repo.get_due_expeditions(now_iso)
        summaries: list[ExpeditionRewardSummary] = []

        for exp in due:
            participants = await self._repo.get_expedition_participants(exp.id)
            distinct_players = len({u for _, u in participants})
            party_mult = 1.0 + max(0, distinct_players - 1) * 0.15
            rewards_by_user: dict[int, tuple[int, str, int]] = {}

            async with self._db.transaction() as conn:
                if not await self._repo.complete_expedition_in_tx(conn, exp.id):
                    continue
                for pet_id, uid in participants:
                    pet = await self._repo.get_pet(pet_id)
                    hunt_stat = pet.total_hunt if pet else 5
                    coins = int((120 + hunt_stat * 6) * party_mult)
                    item_id = random.choice(_EXPEDITION_LOOT_POOL)
                    qty = max(1, int(random.randint(1, 2) * party_mult))

                    await self._repo.set_pet_status_in_tx(
                        conn, pet_id, status="idle", busy_until=None, energy_delta=0
                    )
                    await self._economy_repo.credit_wallet_in_tx(
                        conn, uid, coins, source="pet_expedition", reference_id=f"exp:{exp.id}"
                    )
                    await self._economy_repo.add_item_in_tx(conn, uid, item_id, qty)
                    rewards_by_user[uid] = (coins, item_id, qty)

            summaries.append(
                ExpeditionRewardSummary(expedition=exp, rewards_by_user=rewards_by_user)
            )
        return summaries

    # --- Friendly Pet Duels ---
    async def duel_pets(
        self, user_a: int, user_b: int, *, wager: int = 0
    ) -> DuelResult:
        a, b = int(user_a), int(user_b)
        if a == b:
            raise ValidationError("você não pode duelar consigo mesmo.")
        if wager < 0 or wager > 10_000:
            raise ValidationError("a aposta deve ser entre `0` e `10.000` moedas.")

        pet_a = await self._repo.get_active_pet(a)
        pet_b = await self._repo.get_active_pet(b)
        if pet_a is None or pet_b is None:
            raise ResourceNotFoundError("ambos os membros precisam ter um pet ativo para duelar.")

        score_a = (
            pet_a.total_atk * 1.4
            + pet_a.total_def * 1.1
            + pet_a.total_end * 0.9
            + random.uniform(0.0, 12.0)
        ) * (1.05 if pet_a.is_shiny else 1.0)
        score_b = (
            pet_b.total_atk * 1.4
            + pet_b.total_def * 1.1
            + pet_b.total_end * 0.9
            + random.uniform(0.0, 12.0)
        ) * (1.05 if pet_b.is_shiny else 1.0)

        if score_a >= score_b:
            winner_id, loser_id = a, b
            win_pet, lose_pet = pet_a, pet_b
        else:
            winner_id, loser_id = b, a
            win_pet, lose_pet = pet_b, pet_a

        if wager > 0:
            first, second = (a, b) if a < b else (b, a)
            ref = uuid.uuid4().hex[:10]
            async with (
                self._locks.acquire(f"user:{first}"),
                self._locks.acquire(f"user:{second}"),
                self._db.transaction() as conn,
            ):
                await self._economy_repo.debit_wallet_in_tx(
                    conn, loser_id, wager, source="pet_duel_loss", reference_id=ref
                )
                await self._economy_repo.credit_wallet_in_tx(
                    conn, winner_id, wager, source="pet_duel_win", reference_id=ref
                )

        return DuelResult(
            winner_id=winner_id,
            loser_id=loser_id,
            winner_pet_name=self.species_display(win_pet),
            loser_pet_name=self.species_display(lose_pet),
            wager=wager,
            rounds_summary=f"poder final · `{score_a:.1f}` vs `{score_b:.1f}`",
        )
