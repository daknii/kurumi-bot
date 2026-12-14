from __future__ import annotations

import ast
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import discord

from kurumi.cogs.community import (
    GiveawayJoinButton,
    PollVoteButton,
    SuggestionActionButton,
)
from kurumi.cogs.games import RaidBossView, TreasureChestView, TriviaView
from kurumi.cogs.profile import ProfileEditModal
from kurumi.cogs.social import MarriageProposalButton
from kurumi.cogs.work_zones import WorkShiftView, _ShiftAnswerButton
from kurumi.core.errors import ValidationError
from kurumi.data.loader import TriviaQuestionDef
from kurumi.ui.views import SafeModal, SafeView


def _make_interaction(
    *,
    user_id: int = 100,
    is_done: bool = False,
    client: Any = None,
) -> MagicMock:
    interaction = MagicMock(spec=discord.Interaction)
    interaction.user = MagicMock(spec=discord.Member)
    interaction.user.id = user_id
    interaction.user.mention = f"<@{user_id}>"
    interaction.user.display_name = "Tester"
    interaction.guild = MagicMock(spec=discord.Guild)
    interaction.guild.id = 1
    interaction.client = client or MagicMock()
    interaction.response = MagicMock()
    interaction.response.is_done = MagicMock(return_value=is_done)
    interaction.response.defer = AsyncMock()
    interaction.response.send_message = AsyncMock()
    interaction.response.edit_message = AsyncMock()
    interaction.edit_original_response = AsyncMock()
    interaction.followup = MagicMock()
    interaction.followup.send = AsyncMock()
    return interaction


async def test_safe_view_on_timeout_disables_buttons_and_edits_message() -> None:
    class _DemoView(SafeView):
        @discord.ui.button(label="ok", style=discord.ButtonStyle.primary)
        async def ok_btn(
            self, _interaction: discord.Interaction, _btn: discord.ui.Button[_DemoView]
        ) -> None:
            return None

    view = _DemoView(timeout=1.0)
    msg = MagicMock(spec=discord.Message)
    msg.edit = AsyncMock()
    view.message = msg

    await view.on_timeout()
    assert view.ok_btn.disabled is True
    msg.edit.assert_awaited_once_with(view=view)


async def test_safe_modal_on_error_handles_domain_and_unexpected_errors() -> None:
    class _DemoModal(SafeModal, title="demo"):
        pass

    modal = _DemoModal()
    inter_domain = _make_interaction(is_done=True)
    await modal.on_error(inter_domain, ValidationError("entrada inválida"))
    inter_domain.followup.send.assert_awaited_once()
    assert "entrada inválida" in inter_domain.followup.send.await_args.kwargs["embed"].description

    inter_unexpected = _make_interaction(is_done=False)
    await modal.on_error(inter_unexpected, RuntimeError("db boom"))
    inter_unexpected.response.send_message.assert_awaited_once()
    assert inter_unexpected.response.send_message.await_args.kwargs["ephemeral"] is True


async def test_treasure_chest_defers_before_claiming_and_handles_kurumi_error() -> None:
    order: list[str] = []
    bot = MagicMock()

    async def _claim(_uid: int, _drop_id: str) -> SimpleNamespace:
        order.append("claim")
        return SimpleNamespace(coins=250, item_name="cristal lunar")

    bot.game_service.claim_treasure_chest = AsyncMock(side_effect=_claim)
    view = TreasureChestView(bot)

    interaction = _make_interaction(user_id=55, client=bot)

    async def _defer() -> None:
        order.append("defer")

    interaction.response.defer = AsyncMock(side_effect=_defer)

    await view.btn_claim.callback(interaction)
    assert order == ["defer", "claim"]
    assert view.claimed is True
    interaction.edit_original_response.assert_awaited_once()

    # Error path after defer uses followup.send
    bot2 = MagicMock()
    bot2.game_service.claim_treasure_chest = AsyncMock(
        side_effect=ValidationError("este baú já foi resgatado por outro membro!")
    )
    view2 = TreasureChestView(bot2)
    inter2 = _make_interaction(user_id=56, client=bot2)
    await view2.btn_claim.callback(inter2)
    inter2.response.defer.assert_awaited_once()
    inter2.followup.send.assert_awaited_once()
    assert inter2.followup.send.await_args.kwargs["ephemeral"] is True


async def test_trivia_and_raid_boss_and_work_shift_defer_before_service_calls() -> None:
    # 1. TriviaView
    trivia_order: list[str] = []
    bot = MagicMock()

    async def _record_trivia(_uid: int, *, correct: bool) -> SimpleNamespace:
        trivia_order.append("record_trivia")
        return SimpleNamespace(coins_awarded=50 if correct else 0, current_streak=1, total_wins=1)

    bot.game_service.record_trivia_answer = AsyncMock(side_effect=_record_trivia)
    q = TriviaQuestionDef(
        question_id="q1",
        category="geral",
        question="2+2?",
        options=["3", "4", "5", "6"],
        correct_idx=1,
    )
    trivia_view = TriviaView(bot, 10, q)
    inter = _make_interaction(user_id=10, client=bot)
    inter.response.defer = AsyncMock(side_effect=lambda: trivia_order.append("defer"))
    await trivia_view.handle_answer(inter, 1)
    assert trivia_order == ["defer", "record_trivia"]
    inter.edit_original_response.assert_awaited_once()

    # 2. RaidBossView
    raid_order: list[str] = []

    async def _get_pet(_uid: int) -> None:
        raid_order.append("get_pet")
        return None

    bot.pet_repo.get_active_pet = AsyncMock(side_effect=_get_pet)
    raid_view = RaidBossView(bot, guild_id=1, channel_id=2, boss_name="Dragão", max_hp=500)
    inter2 = _make_interaction(user_id=11, client=bot)
    inter2.response.defer = AsyncMock(side_effect=lambda: raid_order.append("defer"))
    await raid_view.btn_attack.callback(inter2)
    assert raid_order == ["defer", "get_pet"]
    inter2.edit_original_response.assert_awaited_once()

    # 3. WorkShiftView
    shift_order: list[str] = []

    async def _complete_shift(_uid: int, *, won: bool) -> SimpleNamespace:
        shift_order.append("complete_shift")
        return SimpleNamespace(
            won=won,
            job=SimpleNamespace(name="alquimista"),
            coins_earned=120,
            shift_chain=2,
            job_level=3,
        )

    bot.activity_service.complete_shift = AsyncMock(side_effect=_complete_shift)
    shift_view = WorkShiftView(bot, 12, [("10", True), ("11", False)])
    btn = next(c for c in shift_view.children if isinstance(c, _ShiftAnswerButton))
    inter3 = _make_interaction(user_id=12, client=bot)
    inter3.response.defer = AsyncMock(side_effect=lambda: shift_order.append("defer"))
    await btn.callback(inter3)
    assert shift_order == ["defer", "complete_shift"]
    inter3.edit_original_response.assert_awaited_once()


async def test_profile_edit_modal_defers_before_update_profile() -> None:
    order: list[str] = []
    bot = MagicMock()

    async def _update_profile(*_args: object, **_kwargs: object) -> None:
        order.append("update_profile")

    bot.user_repo.update_profile = AsyncMock(side_effect=_update_profile)
    modal = ProfileEditModal(bot, current_bio="ola", current_color="#d64550", current_banner="")
    inter = _make_interaction(user_id=20, client=bot)
    inter.response.defer = AsyncMock(side_effect=lambda **_kw: order.append("defer"))

    await modal.on_submit(inter)
    assert order == ["defer", "update_profile"]
    inter.followup.send.assert_awaited_once()


async def test_dynamic_items_reconstruct_from_custom_id_and_work_without_parent_view() -> None:
    bot = MagicMock()
    bot.community_repo.get_giveaway = AsyncMock(return_value=SimpleNamespace(status="active"))
    bot.community_repo.toggle_giveaway_entry = AsyncMock(return_value=(True, 5))
    bot.community_repo.vote_suggestion = AsyncMock(return_value=(3, 1))
    bot.community_repo.get_suggestion = AsyncMock(
        return_value=SimpleNamespace(id=9, content="mais eventos", status="open", author_id=7)
    )
    bot.community_repo.get_poll = AsyncMock(
        return_value=SimpleNamespace(
            id=4, status="active", question="qual anime?", options=["a", "b"], multi_select=False
        )
    )
    bot.community_repo.vote_poll = AsyncMock(return_value={0: 2, 1: 1})
    bot.social_service.accept_marriage = AsyncMock()

    # GiveawayJoinButton
    gw_match = re.fullmatch(GiveawayJoinButton.__discord_ui_compiled_template__, "kurumi:gw:42")
    assert gw_match is not None
    gw_inter = _make_interaction(user_id=101, client=bot)
    gw_btn = await GiveawayJoinButton.from_custom_id(gw_inter, MagicMock(), gw_match)
    await gw_btn.callback(gw_inter)
    gw_inter.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
    gw_inter.followup.send.assert_awaited_once()

    # SuggestionActionButton
    sug_match = re.fullmatch(
        SuggestionActionButton.__discord_ui_compiled_template__, "kurumi:sug:9:up"
    )
    assert sug_match is not None
    sug_inter = _make_interaction(user_id=102, client=bot)
    sug_btn = await SuggestionActionButton.from_custom_id(sug_inter, MagicMock(), sug_match)
    await sug_btn.callback(sug_inter)
    sug_inter.response.defer.assert_awaited_once()
    sug_inter.edit_original_response.assert_awaited_once()

    # PollVoteButton
    poll_match = re.fullmatch(PollVoteButton.__discord_ui_compiled_template__, "kurumi:poll:4:0")
    assert poll_match is not None
    poll_inter = _make_interaction(user_id=103, client=bot)
    poll_btn = await PollVoteButton.from_custom_id(poll_inter, MagicMock(), poll_match)
    await poll_btn.callback(poll_inter)
    poll_inter.response.defer.assert_awaited_once()
    poll_inter.edit_original_response.assert_awaited_once()

    # MarriageProposalButton
    marry_match = re.fullmatch(
        MarriageProposalButton.__discord_ui_compiled_template__, "kurumi:marry:10:20:accept"
    )
    assert marry_match is not None
    marry_inter = _make_interaction(user_id=20, client=bot)
    marry_btn = await MarriageProposalButton.from_custom_id(marry_inter, MagicMock(), marry_match)
    await marry_btn.callback(marry_inter)
    marry_inter.response.defer.assert_awaited_once()
    bot.social_service.accept_marriage.assert_awaited_once_with(10, 20)
    marry_inter.edit_original_response.assert_awaited_once()

    # DynamicItem error fallback after restart
    bot.social_service.accept_marriage = AsyncMock(side_effect=ValidationError("pedido expirado"))
    marry_err_inter = _make_interaction(user_id=20, is_done=True, client=bot)
    await marry_btn.callback(marry_err_inter)
    marry_err_inter.followup.send.assert_awaited_once()
    assert "pedido expirado" in marry_err_inter.followup.send.await_args.kwargs["embed"].description


def test_ast_all_views_and_modals_inherit_safe_bases() -> None:
    kurumi_root = Path(__file__).resolve().parents[2] / "kurumi"
    offenders: list[str] = []

    for py_file in sorted(kurumi_root.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            bases = [ast.unparse(b) for b in node.bases]
            if any(b in ("discord.ui.View", "View") for b in bases) and node.name != "SafeView":
                offenders.append(f"{py_file.name}:{node.name} inherits bare discord.ui.View")
            if any(b in ("discord.ui.Modal", "Modal") for b in bases) and node.name != "SafeModal":
                offenders.append(f"{py_file.name}:{node.name} inherits bare discord.ui.Modal")

    assert offenders == []
