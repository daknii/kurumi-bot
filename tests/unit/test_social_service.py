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

    # Canceling a pending proposal marks it declined
    await svc.cancel_marriage_proposal(10, 20)
    assert await svc.expire_marriage_proposal(10, 20) is False

    # Can propose and accept again after cancellation
    await svc.propose_marriage(20, 10)
    marriage = await svc.accept_marriage(20, 10)
    assert marriage.status == "married"


async def test_interact_catalog_and_cog_choices_match(
    db: Database,
    event_bus: ReliableEventBus,
) -> None:
    from kurumi.cogs.social import Social

    expected_actions = {
        "hug",
        "pat",
        "kiss",
        "slap",
        "poke",
        "cuddle",
        "wave",
        "highfive",
        "bang",
        "bite",
        "bye",
        "cheeks",
        "feed",
        "handhold",
        "hi",
        "kick",
        "knockout",
        "lick",
        "punch",
    }

    social_repo = SocialRepository(db)
    svc = SocialService(db, social_repo, event_bus, LockManager())
    catalog = svc.interact_actions()
    assert set(catalog.keys()) == expected_actions

    required_keys = {"label", "template", "return_label", "api_endpoint", "counter_label"}
    for action_name, meta in catalog.items():
        assert required_keys.issubset(meta.keys()), f"missing keys for {action_name}"
        assert meta.get("provider", "nekos_best") in {"nekos_best", "otakugifs"}
        rendered = meta["template"].format(actor="<@1>", target="<@2>")
        assert "<@1>" in rendered and "<@2>" in rendered

    acao_param = Social.interact.parameters[0]
    choice_values = {c.value for c in acao_param.choices}
    assert choice_values == expected_actions
    assert len(acao_param.choices) <= 25


async def test_new_interact_actions_and_gif_providers(
    db: Database,
    event_bus: ReliableEventBus,
) -> None:
    from typing import Any

    from kurumi.services.social_service import GIF_USER_AGENT

    class _FakeResp:
        def __init__(self, status: int, payload: dict[str, Any]) -> None:
            self.status = status
            self._payload = payload

        async def __aenter__(self) -> _FakeResp:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def json(self) -> dict[str, Any]:
            return self._payload

    class _FakeSession:
        def __init__(self, responses: list[tuple[int, dict[str, Any]]]) -> None:
            self._responses = list(responses)
            self.calls: list[tuple[str, dict[str, str] | None]] = []

        def get(
            self,
            url: str,
            *,
            headers: dict[str, str] | None = None,
            timeout: Any = None,
        ) -> _FakeResp:
            del timeout
            self.calls.append((url, headers))
            status, payload = self._responses.pop(0)
            return _FakeResp(status, payload)

    social_repo = SocialRepository(db)
    svc = SocialService(db, social_repo, event_bus, LockManager())

    # nekos_best action (bang -> shoot) with anti-repeat retry
    nekos_session = _FakeSession(
        [
            (200, {"results": [{"url": "https://nekos.best/api/v2/shoot/1.gif", "anime_name": "Date A Live"}]}),
            (200, {"results": [{"url": "https://nekos.best/api/v2/shoot/1.gif", "anime_name": "Date A Live"}]}),
            (200, {"results": [{"url": "https://nekos.best/api/v2/shoot/2.gif", "anime_name": "Lycoris Recoil"}]}),
        ]
    )
    r1 = await svc.perform_interaction(
        actor_id=1,
        target_id=2,
        action_type="bang",
        channel_id=99,
        http_session=nekos_session,  # type: ignore[arg-type]
    )
    assert r1.gif_url == "https://nekos.best/api/v2/shoot/1.gif"
    assert r1.anime_name == "Date A Live"
    assert nekos_session.calls[0][0] == "https://nekos.best/api/v2/shoot"
    assert nekos_session.calls[0][1] == {"User-Agent": GIF_USER_AGENT}

    r2 = await svc.perform_interaction(
        actor_id=1,
        target_id=2,
        action_type="bang",
        channel_id=99,
        http_session=nekos_session,  # type: ignore[arg-type]
    )
    assert r2.gif_url == "https://nekos.best/api/v2/shoot/2.gif"
    assert r2.anime_name == "Lycoris Recoil"
    assert r2.target_received == 2

    # otakugifs action (cheeks -> pinch, lick -> lick)
    otaku_session = _FakeSession(
        [
            (200, {"url": "https://cdn.otakugifs.xyz/gifs/pinch-1.gif"}),
            (200, {"url": "https://cdn.otakugifs.xyz/gifs/lick-1.gif"}),
        ]
    )
    r_cheeks = await svc.perform_interaction(
        actor_id=1,
        target_id=2,
        action_type="cheeks",
        channel_id=99,
        http_session=otaku_session,  # type: ignore[arg-type]
    )
    assert r_cheeks.gif_url == "https://cdn.otakugifs.xyz/gifs/pinch-1.gif"
    assert r_cheeks.anime_name is None
    assert otaku_session.calls[0][0] == "https://api.otakugifs.xyz/gif?reaction=pinch&format=gif"

    r_lick = await svc.perform_interaction(
        actor_id=1,
        target_id=2,
        action_type="lick",
        channel_id=99,
        http_session=otaku_session,  # type: ignore[arg-type]
    )
    assert r_lick.gif_url == "https://cdn.otakugifs.xyz/gifs/lick-1.gif"
    assert otaku_session.calls[1][0] == "https://api.otakugifs.xyz/gif?reaction=lick&format=gif"


