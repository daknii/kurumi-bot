from __future__ import annotations

import ast
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import discord

from kurumi.cogs.community import (
    GiveawayJoinButton,
    PollVoteButton,
    SuggestionActionButton,
)
from kurumi.cogs.economy import Economy
from kurumi.cogs.games import RaidBossView, TreasureChestView, TriviaView
from kurumi.cogs.profile import Profile, ProfileEditModal
from kurumi.cogs.social import MarriageProposalButton
from kurumi.cogs.work_zones import WorkShiftView, WorkZones, _ShiftAnswerButton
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


async def test_editar_perfil_opens_modal_with_empty_defaults_on_db_timeout() -> None:
    bot = MagicMock()
    bot.user_repo.get_profile = AsyncMock(side_effect=TimeoutError())
    cog = Profile(bot)
    inter = _make_interaction(user_id=30, client=bot)
    inter.response.send_modal = AsyncMock()

    await cast(Any, cog.editar_perfil.callback)(cog, inter)

    inter.response.send_modal.assert_awaited_once()
    assert inter.response.send_modal.await_args is not None
    modal = inter.response.send_modal.await_args.args[0]
    assert isinstance(modal, ProfileEditModal)
    assert modal.bio_input.default == ""
    assert modal.color_input.default == ""
    assert modal.banner_input.default == ""


async def test_slash_commands_defer_before_service_calls() -> None:
    # 1. /daily defers before claim_daily
    daily_order: list[str] = []
    bot = MagicMock()

    async def _claim_daily(_uid: int) -> SimpleNamespace:
        daily_order.append("claim_daily")
        return SimpleNamespace(coins_awarded=300, streak=2, best_streak=5, new_balance=900)

    bot.economy_service.claim_daily = AsyncMock(side_effect=_claim_daily)
    econ_cog = Economy(bot)
    inter = _make_interaction(user_id=40, client=bot)
    inter.response.defer = AsyncMock(side_effect=lambda **_kw: daily_order.append("defer"))

    await cast(Any, econ_cog.daily.callback)(econ_cog, inter)
    assert daily_order == ["defer", "claim_daily"]
    inter.followup.send.assert_awaited_once()

    # 2. /coletar (via _run_gather) defers before gather service call
    gather_order: list[str] = []

    async def _gather(_uid: int, _kind: str, _zone_id: str) -> SimpleNamespace:
        gather_order.append("gather")
        return SimpleNamespace(
            zone=SimpleNamespace(name="bosque da lua"),
            quantity=2,
            item_name="flor lunar",
        )

    bot.activity_service.gather = AsyncMock(side_effect=_gather)
    work_cog = WorkZones(bot)
    inter2 = _make_interaction(user_id=41, client=bot)
    inter2.response.defer = AsyncMock(side_effect=lambda **_kw: gather_order.append("defer"))

    await cast(Any, work_cog.coletar.callback)(work_cog, inter2)
    assert gather_order == ["defer", "gather"]
    inter2.followup.send.assert_awaited_once()


def _is_command_decorator(dec: ast.expr) -> bool:
    return (
        isinstance(dec, ast.Call)
        and isinstance(dec.func, ast.Attribute)
        and dec.func.attr == "command"
    )


def _is_interaction_response(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Await)
        and isinstance(node.value, ast.Call)
        and "interaction.response." in ast.unparse(node.value.func)
    )


def _find_awaits_before_response(
    stmts: list[ast.stmt], responded: bool = False
) -> tuple[list[tuple[int, str]], bool]:
    issues: list[tuple[int, str]] = []
    for stmt in stmts:
        if responded:
            break
        if isinstance(stmt, ast.Expr) and _is_interaction_response(stmt.value):
            responded = True
            continue
        if isinstance(stmt, ast.Return):
            if stmt.value is not None:
                for sub in ast.walk(stmt.value):
                    if isinstance(sub, ast.Await) and not _is_interaction_response(sub):
                        issues.append((stmt.lineno, ast.unparse(sub)))
            return issues, True
        if isinstance(stmt, ast.If):
            for sub in ast.walk(stmt.test):
                if isinstance(sub, ast.Await) and not _is_interaction_response(sub):
                    issues.append((stmt.lineno, ast.unparse(sub)))
            b_issues, b_term = _find_awaits_before_response(stmt.body, responded)
            e_issues, e_term = _find_awaits_before_response(stmt.orelse, responded)
            issues.extend(b_issues)
            issues.extend(e_issues)
            if b_term and e_term:
                responded = True
            continue
        if isinstance(stmt, ast.Try):
            b_issues, b_term = _find_awaits_before_response(stmt.body, responded)
            issues.extend(b_issues)
            for handler in stmt.handlers:
                h_issues, _ = _find_awaits_before_response(handler.body, responded)
                issues.extend(h_issues)
            if stmt.orelse:
                o_issues, _ = _find_awaits_before_response(
                    stmt.orelse, responded or b_term
                )
                issues.extend(o_issues)
            if b_term:
                responded = True
            continue
        stmt_responded = False
        for sub in ast.walk(stmt):
            if isinstance(sub, ast.Await):
                if _is_interaction_response(sub):
                    stmt_responded = True
                else:
                    issues.append((stmt.lineno, ast.unparse(sub)))
        if stmt_responded:
            responded = True
    return issues, responded


def test_ast_all_slash_commands_defer_before_async_io() -> None:
    cogs_dir = Path(__file__).resolve().parents[2] / "kurumi" / "cogs"
    offenders: list[str] = []
    saw_editar_perfil = False
    saw_run_gather = False

    gather_delegates = {
        ("work_zones.py", "minerar"),
        ("work_zones.py", "pescar"),
        ("work_zones.py", "coletar"),
    }

    for py_file in sorted(cogs_dir.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.AsyncFunctionDef):
                continue
            if py_file.name == "work_zones.py" and node.name == "_run_gather":
                saw_run_gather = True
                helper_issues, _ = _find_awaits_before_response(node.body)
                for lineno, expr in helper_issues:
                    offenders.append(
                        f"{py_file.name}:{lineno} _run_gather awaits before response/defer: {expr}"
                    )
                continue
            if not any(_is_command_decorator(d) for d in node.decorator_list):
                continue
            issues, _ = _find_awaits_before_response(node.body)
            if (py_file.name, node.name) == ("profile.py", "editar_perfil"):
                saw_editar_perfil = True
                assert all("asyncio.wait_for" in expr for _, expr in issues), (
                    f"editar_perfil has unbounded await before send_modal: {issues}"
                )
                continue
            if (py_file.name, node.name) in gather_delegates:
                assert all("_run_gather(" in expr for _, expr in issues), (
                    f"{node.name} has unexpected await before _run_gather: {issues}"
                )
                continue
            for lineno, expr in issues:
                offenders.append(
                    f"{py_file.name}:{lineno} {node.name} awaits before response/defer: {expr}"
                )

    assert saw_editar_perfil is True
    assert saw_run_gather is True
    assert offenders == []
