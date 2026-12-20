from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import aiohttp

from kurumi.core.cache import BoundedTTLCache
from kurumi.core.errors import (
    ConflictError,
    CooldownActiveError,
    PermissionDeniedError,
    ResourceNotFoundError,
    ValidationError,
)
from kurumi.core.events import DomainEvent, EventBusProtocol
from kurumi.core.locks import LockManager
from kurumi.db.interfaces import DatabaseProtocol
from kurumi.db.repositories.social_repo import (
    LoveTreeRecord,
    MarriageRecord,
    SocialRepository,
)

GIFS_CATALOG_PATH = Path(__file__).resolve().parent.parent / "data" / "gifs.json"
GIF_USER_AGENT = "KurumiBot/1.0"
CHARISMA_COOLDOWN_HOURS = 6
LOVE_TREE_MAX_LEVEL = 30
LOVE_TREE_XP_PER_LEVEL = 100


@dataclass(slots=True)
class InteractionResult:
    action_type: str
    template: str
    return_label: str
    counter_label: str
    target_received: int
    pair_count: int
    gif_url: str | None
    anime_name: str | None


@dataclass(slots=True)
class CharismaResult:
    giver_id: int
    target_id: int
    new_points: int


@dataclass(slots=True)
class TreeWaterResult:
    tree: LoveTreeRecord
    leveled_up: bool
    both_watered_today: bool


@dataclass(slots=True)
class ShipResult:
    percent: int
    ship_name: str
    verdict: str


class SocialService:
    """Handles roleplay interactions, GIF anti-repeat, charisma, marriages, love trees, blocks, and /ship."""

    def __init__(
        self,
        db: DatabaseProtocol,
        social_repo: SocialRepository,
        event_bus: EventBusProtocol,
        locks: LockManager,
        *,
        gifs_path: Path = GIFS_CATALOG_PATH,
    ) -> None:
        self._db = db
        self._repo = social_repo
        self._event_bus = event_bus
        self._locks = locks
        self._gifs: dict[str, dict[str, dict[str, str]]] = json.loads(
            gifs_path.read_text(encoding="utf-8")
        )
        # Prevents repeating the exact same GIF in a channel for 3 minutes
        self._recent_gifs: BoundedTTLCache[tuple[int, str], str] = BoundedTTLCache(
            maxsize=1024, ttl_seconds=180.0
        )

    def interact_actions(self) -> dict[str, dict[str, str]]:
        return self._gifs.get("interact", {})

    def act_actions(self) -> dict[str, dict[str, str]]:
        return self._gifs.get("act", {})

    async def fetch_anime_gif(
        self,
        session: aiohttp.ClientSession,
        endpoint: str,
        *,
        provider: str = "nekos_best",
        channel_id: int = 0,
    ) -> tuple[str | None, str | None]:
        """Fetch a safe anime GIF from nekos.best or otakugifs with anti-repeat per channel."""
        cache_key = (channel_id, f"{provider}:{endpoint}")
        last_url = self._recent_gifs.get(cache_key)
        url_out: str | None = None
        anime_name: str | None = None
        timeout = aiohttp.ClientTimeout(total=4)
        headers = {"User-Agent": GIF_USER_AGENT}

        if provider == "otakugifs":
            request_url = f"https://api.otakugifs.xyz/gif?reaction={endpoint}&format=gif"
        else:
            request_url = f"https://nekos.best/api/v2/{endpoint}"

        for _ in range(2):
            try:
                async with session.get(
                    request_url,
                    headers=headers,
                    timeout=timeout,
                ) as resp:
                    if resp.status != 200:
                        break
                    data: dict[str, Any] = await resp.json()
                    if provider == "otakugifs":
                        candidate = str(data.get("url") or "")
                        anime_name = None
                    else:
                        results = data.get("results") or []
                        if not results:
                            break
                        candidate = str(results[0].get("url") or "")
                        anime_name = str(results[0].get("anime_name") or "") or None
                    if candidate:
                        url_out = candidate
                        if candidate != last_url:
                            break
            except Exception:
                break

        if url_out and channel_id:
            self._recent_gifs.set(cache_key, url_out)
        return url_out, anime_name

    async def perform_interaction(
        self,
        *,
        actor_id: int,
        target_id: int,
        action_type: str,
        channel_id: int = 0,
        http_session: aiohttp.ClientSession | None = None,
    ) -> InteractionResult:
        meta = self.interact_actions().get(action_type)
        if meta is None:
            raise ValidationError(f"ação `{action_type}` não encontrada.")

        aid, tid = int(actor_id), int(target_id)
        if aid == tid:
            raise ValidationError("você não pode usar essa interação em si mesmo.")
        if await self._repo.is_blocked_between(aid, tid):
            raise PermissionDeniedError("esta interação está bloqueada entre vocês.")

        async with self._db.transaction() as conn:
            target_received, pair_count, actor_total = await self._repo.record_interaction_in_tx(
                conn,
                actor_id=aid,
                target_id=tid,
                action_type=action_type,
            )
            await self._event_bus.enqueue_in_tx(
                conn,
                DomainEvent(
                    event_type="social.interaction",
                    idempotency_key=f"social_int:{aid}:{actor_total}",
                    payload={
                        "user_id": aid,
                        "target_id": tid,
                        "action_type": action_type,
                        "total_given": actor_total,
                    },
                    durable=True,
                ),
            )

        gif_url: str | None = None
        anime_name: str | None = None
        if http_session is not None:
            gif_url, anime_name = await self.fetch_anime_gif(
                http_session,
                meta["api_endpoint"],
                provider=meta.get("provider", "nekos_best"),
                channel_id=channel_id,
            )

        return InteractionResult(
            action_type=action_type,
            template=meta["template"],
            return_label=meta["return_label"],
            counter_label=meta["counter_label"],
            target_received=target_received,
            pair_count=pair_count,
            gif_url=gif_url,
            anime_name=anime_name,
        )

    async def give_charisma(
        self,
        giver_id: int,
        target_id: int,
        *,
        now: datetime | None = None,
    ) -> CharismaResult:
        gid, tid = int(giver_id), int(target_id)
        if gid == tid:
            raise ValidationError("você não pode dar carisma para si mesmo.")
        if await self._repo.is_blocked_between(gid, tid):
            raise PermissionDeniedError("não é possível enviar carisma para este membro.")

        current = now or datetime.now(UTC)
        async with self._locks.acquire(f"rep:{gid}"), self._db.transaction() as conn:
            rec = await self._repo.get_charisma(gid)
            if rec.last_given_at:
                last_dt = datetime.fromisoformat(rec.last_given_at.replace("Z", "+00:00"))
                elapsed = current - last_dt
                cd = timedelta(hours=CHARISMA_COOLDOWN_HOURS)
                if elapsed < cd:
                    rem = (cd - elapsed).total_seconds()
                    h = int(rem // 3600)
                    m = int((rem % 3600) // 60)
                    raise CooldownActiveError(
                        rem,
                        user_message=f"você poderá dar carisma novamente em `{h}h {m}m`.",
                    )

            now_iso = current.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            new_points = await self._repo.grant_charisma_in_tx(
                conn, giver_id=gid, target_id=tid, now_iso=now_iso
            )
            await self._event_bus.enqueue_in_tx(
                conn,
                DomainEvent(
                    event_type="social.charisma_received",
                    idempotency_key=f"charisma:{tid}:{new_points}",
                    payload={"user_id": tid, "giver_id": gid, "total_points": new_points},
                    durable=True,
                ),
            )

        return CharismaResult(giver_id=gid, target_id=tid, new_points=new_points)

    async def propose_marriage(self, proposer_id: int, target_id: int) -> int:
        pid, tid = int(proposer_id), int(target_id)
        if pid == tid:
            raise ValidationError("você não pode se casar consigo mesmo.")
        if await self._repo.is_blocked_between(pid, tid):
            raise PermissionDeniedError("não é possível propor casamento para este membro.")

        existing = await self._repo.get_marriage_between(pid, tid)
        if existing is not None and existing.status == "married":
            raise ConflictError("vocês já estão casados!")

        async with self._db.transaction() as conn:
            return await self._repo.create_or_reopen_proposal_in_tx(
                conn, proposer_id=pid, target_id=tid
            )

    async def accept_marriage(self, proposer_id: int, target_id: int) -> MarriageRecord:
        existing = await self._repo.get_marriage_between(proposer_id, target_id)
        if existing is None or existing.status != "pending":
            raise ResourceNotFoundError("nenhum pedido de casamento pendente encontrado.")

        now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        async with self._db.transaction() as conn:
            await self._repo.accept_marriage_in_tx(conn, existing.id, now_iso)
            for uid in (existing.user_a, existing.user_b):
                await self._event_bus.enqueue_in_tx(
                    conn,
                    DomainEvent(
                        event_type="social.married",
                        idempotency_key=f"married:{uid}:{existing.id}",
                        payload={"user_id": uid, "marriage_id": existing.id, "count": 1},
                        durable=True,
                    ),
                )

        updated = await self._repo.get_marriage_between(proposer_id, target_id)
        assert updated is not None
        return updated

    async def decline_marriage(self, proposer_id: int, target_id: int) -> None:
        existing = await self._repo.get_marriage_between(proposer_id, target_id)
        if existing is None or existing.status != "pending":
            raise ResourceNotFoundError("nenhum pedido de casamento pendente encontrado.")
        async with self._db.transaction() as conn:
            await self._repo.set_marriage_status_in_tx(conn, existing.id, "declined")

    async def cancel_marriage_proposal(self, user_id: int, target_id: int) -> None:
        existing = await self._repo.get_marriage_between(user_id, target_id)
        if existing is None or existing.status != "pending":
            raise ResourceNotFoundError("nenhum pedido de casamento pendente encontrado.")
        async with self._db.transaction() as conn:
            await self._repo.set_marriage_status_in_tx(conn, existing.id, "declined")

    async def expire_marriage_proposal(self, proposer_id: int, target_id: int) -> bool:
        existing = await self._repo.get_marriage_between(proposer_id, target_id)
        if existing is None or existing.status != "pending":
            return False
        async with self._db.transaction() as conn:
            await self._repo.set_marriage_status_in_tx(conn, existing.id, "declined")
        return True

    async def divorce(self, user_id: int, partner_id: int) -> None:
        existing = await self._repo.get_marriage_between(user_id, partner_id)
        if existing is None or existing.status != "married":
            raise ResourceNotFoundError("vocês não estão casados no momento.")
        async with self._db.transaction() as conn:
            await self._repo.set_marriage_status_in_tx(conn, existing.id, "divorced")

    async def water_love_tree(
        self, user_id: int, *, now: datetime | None = None
    ) -> TreeWaterResult:
        uid = int(user_id)
        marriage = await self._repo.get_active_marriage_for_user(uid)
        if marriage is None:
            raise ResourceNotFoundError("você precisa estar casado(a) para cuidar de uma árvore do amor.")

        today = (now or datetime.now(UTC)).strftime("%Y-%m-%d")
        async with self._locks.acquire(f"tree:{marriage.id}"), self._db.transaction() as conn:
            tree = await self._repo.get_love_tree(marriage.id)
            if tree is None:
                await self._repo.accept_marriage_in_tx(conn, marriage.id, today)
                tree = await self._repo.get_love_tree(marriage.id)
                assert tree is not None

            is_a = uid == marriage.user_a
            last_a = tree.last_watered_a
            last_b = tree.last_watered_b

            if (is_a and last_a == today) or (not is_a and last_b == today):
                raise CooldownActiveError(
                    3600.0,
                    user_message="você já regou a árvore hoje! volte amanhã (00:00 utc).",
                )

            if is_a:
                last_a = today
            else:
                last_b = today

            both_watered = last_a == today and last_b == today
            xp_gain = 50 if both_watered else 25
            new_xp = tree.xp + xp_gain
            new_level = tree.level
            leveled_up = False
            while new_level < LOVE_TREE_MAX_LEVEL and new_xp >= LOVE_TREE_XP_PER_LEVEL:
                new_xp -= LOVE_TREE_XP_PER_LEVEL
                new_level += 1
                leveled_up = True

            await self._repo.update_love_tree_in_tx(
                conn,
                marriage.id,
                level=new_level,
                xp=new_xp,
                last_watered_a=last_a,
                last_watered_b=last_b,
            )

        refreshed = await self._repo.get_love_tree(marriage.id)
        assert refreshed is not None
        return TreeWaterResult(
            tree=refreshed,
            leveled_up=leveled_up,
            both_watered_today=both_watered,
        )

    @staticmethod
    def compute_ship(u1_id: int, u2_id: int, name1: str, name2: str) -> ShipResult:
        a, b = (u1_id, u2_id) if u1_id < u2_id else (u2_id, u1_id)
        digest = hashlib.sha256(f"kurumi-ship:{a}:{b}".encode()).digest()
        percent = int.from_bytes(digest[:2], "big") % 101

        n1 = name1.strip().lower() or "a"
        n2 = name2.strip().lower() or "b"
        ship_name = n1[: max(1, len(n1) // 2)] + n2[len(n2) // 2 :]

        if percent >= 90:
            verdict = "almas gêmeas! combinação perfeita."
        elif percent >= 70:
            verdict = "muita química no ar!"
        elif percent >= 45:
            verdict = "tem futuro, vale a tentativa."
        elif percent >= 20:
            verdict = "talvez como bons amigos..."
        else:
            verdict = "melhor manter distância segura."

        return ShipResult(percent=percent, ship_name=ship_name, verdict=verdict)
