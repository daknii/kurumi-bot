from __future__ import annotations

import asyncio
import contextlib
import random
import time
import uuid
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from kurumi.core.errors import KurumiError
from kurumi.data.loader import TriviaQuestionDef
from kurumi.services.game_service import (
    eight_ball,
    pick_choice,
    roll_dice,
    scramble_word,
)
from kurumi.ui.cards import RaidBossCardData, render_raid_boss_card
from kurumi.ui.embeds import error_embed, info_embed, success_embed
from kurumi.ui.views import SafeModal, SafeView

if TYPE_CHECKING:
    from kurumi.core.bot import KurumiBot

_CATEGORY_LABELS = {
    "anime": "anime",
    "games": "games",
    "geral": "geral",
    "ciencia": "ciência",
}

_TTT_WINS: tuple[tuple[int, int, int], ...] = (
    (0, 1, 2),
    (3, 4, 5),
    (6, 7, 8),
    (0, 3, 6),
    (1, 4, 7),
    (2, 5, 8),
    (0, 4, 8),
    (2, 4, 6),
)

_RPS_EMOJI = {"pedra": "🪨", "papel": "📄", "tesoura": "✂️"}
_RPS_BEATS = {"pedra": "tesoura", "papel": "pedra", "tesoura": "papel"}


def _hp_bar(current: int, maximum: int, width: int = 14) -> str:
    ratio = max(0.0, min(1.0, current / max(1, maximum)))
    filled = round(ratio * width)
    return "█" * filled + "░" * (width - filled)


# ---------------------------------------------------------------------------
# 1. Trivia View
# ---------------------------------------------------------------------------


class TriviaView(SafeView):
    def __init__(
        self,
        bot: KurumiBot,
        author_id: int,
        question: TriviaQuestionDef,
    ) -> None:
        super().__init__(timeout=20.0)
        self.bot = bot
        self.author_id = author_id
        self.question = question
        self.answered = False

        labels = ["a", "b", "c", "d"]
        for idx, opt in enumerate(question.options):
            btn = _TriviaOptionButton(
                index=idx,
                label=f"{labels[idx]}) {opt}"[:80],
            )
            self.add_item(btn)

    async def handle_answer(
        self, interaction: discord.Interaction, chosen_idx: int
    ) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=error_embed("apenas quem iniciou este trivia pode responder."),
                ephemeral=True,
            )
            return
        if self.answered:
            await interaction.response.defer()
            return
        self.answered = True
        await interaction.response.defer()

        correct = chosen_idx == self.question.correct_idx
        result = await self.bot.game_service.record_trivia_answer(
            self.author_id, correct=correct
        )

        for child in self.children:
            if isinstance(child, _TriviaOptionButton):
                child.disabled = True
                if child.index == self.question.correct_idx:
                    child.style = discord.ButtonStyle.success
                elif child.index == chosen_idx and not correct:
                    child.style = discord.ButtonStyle.danger
                else:
                    child.style = discord.ButtonStyle.secondary

        correct_text = self.question.options[self.question.correct_idx]
        if correct:
            reward_line = (
                f"recompensa · `+{result.coins_awarded:,} moedas`"
                if result.coins_awarded > 0
                else "recompensa · `em cooldown anti-farm` (vitória e sequência contaram!)"
            )
            desc = (
                f"**{self.question.question}**\n\n"
                f"resposta correta! (`{correct_text}`)\n"
                f"{reward_line} · sequência · `{result.current_streak}` · acertos · `{result.total_wins}`"
            )
            embed = success_embed(desc, title="trivia · acertou!")
        else:
            desc = (
                f"**{self.question.question}**\n\n"
                f"ops, resposta errada! a correta era **{correct_text}**.\n"
                f"sua sequência foi zerada."
            )
            embed = error_embed(desc, title="trivia · errou")

        self.stop()
        await interaction.edit_original_response(embed=embed, view=self)

    async def on_timeout(self) -> None:
        if self.answered:
            return
        self.answered = True
        await self.bot.game_service.record_trivia_answer(self.author_id, correct=False)
        for child in self.children:
            if isinstance(child, _TriviaOptionButton):
                child.disabled = True
                if child.index == self.question.correct_idx:
                    child.style = discord.ButtonStyle.success
        if self.message is not None:
            correct_text = self.question.options[self.question.correct_idx]
            embed = error_embed(
                f"**{self.question.question}**\n\ntempo esgotado! a resposta correta era **{correct_text}**.",
                title="trivia · tempo esgotado",
            )
            with contextlib.suppress(discord.HTTPException):
                await self.message.edit(embed=embed, view=self)


class _TriviaOptionButton(discord.ui.Button[TriviaView]):
    def __init__(self, *, index: int, label: str) -> None:
        super().__init__(
            label=label,
            style=discord.ButtonStyle.primary,
            row=index // 2,
        )
        self.index = index

    async def callback(self, interaction: discord.Interaction) -> None:
        assert self.view is not None
        await self.view.handle_answer(interaction, self.index)


# ---------------------------------------------------------------------------
# 2. Tic-Tac-Toe PvP View
# ---------------------------------------------------------------------------


class TicTacToeView(SafeView):
    def __init__(
        self,
        bot: KurumiBot,
        player_x: discord.Member,
        player_o: discord.Member,
        wager: int = 0,
    ) -> None:
        super().__init__(timeout=120.0)
        self.bot = bot
        self.player_x = player_x
        self.player_o = player_o
        self.wager = wager
        self.board: list[str] = [""] * 9
        self.turn = "X"
        self.finished = False

        for idx in range(9):
            self.add_item(_TTTButton(idx))

    @property
    def current_player(self) -> discord.Member:
        return self.player_x if self.turn == "X" else self.player_o

    def build_embed(self, status_line: str | None = None) -> discord.Embed:
        wager_txt = f" · aposta `{self.wager:,} moedas`" if self.wager > 0 else ""
        line = status_line or f"vez de {self.current_player.mention} (`{self.turn.lower()}`)"
        return info_embed(
            f"❌ {self.player_x.mention} vs ⭕ {self.player_o.mention}{wager_txt}\n\n{line}",
            title="jogo da velha",
        )

    async def make_move(self, interaction: discord.Interaction, idx: int) -> None:
        if self.finished:
            await interaction.response.defer()
            return
        if interaction.user.id != self.current_player.id:
            await interaction.response.send_message(
                embed=error_embed("aguarde a sua vez de jogar."),
                ephemeral=True,
            )
            return
        if self.board[idx]:
            await interaction.response.defer()
            return

        mark = self.turn
        self.board[idx] = mark
        for child in self.children:
            if isinstance(child, _TTTButton) and child.cell_idx == idx:
                child.label = "❌" if mark == "X" else "⭕"
                child.style = (
                    discord.ButtonStyle.danger
                    if mark == "X"
                    else discord.ButtonStyle.primary
                )
                child.disabled = True

        winner_mark = self._check_winner()
        if winner_mark is not None:
            self.finished = True
            self._disable_all()
            await interaction.response.defer()
            winner = self.player_x if winner_mark == "X" else self.player_o
            loser = self.player_o if winner_mark == "X" else self.player_x
            try:
                settlement = await self.bot.game_service.record_minigame_win(
                    winner.id, "tictactoe", loser_id=loser.id, wager=self.wager
                )
                extras: list[str] = []
                if settlement.wager_won > 0:
                    extras.append(f"+{settlement.wager_won:,} moedas da aposta")
                if settlement.coins_awarded > 0:
                    extras.append(f"+{settlement.coins_awarded:,} moedas de bônus")
                reward_txt = f" ({' · '.join(extras)})" if extras else ""
                embed = success_embed(
                    f"❌ {self.player_x.mention} vs ⭕ {self.player_o.mention}\n\n"
                    f"🏆 {winner.mention} venceu o jogo da velha!{reward_txt}",
                    title="jogo da velha · fim de jogo",
                )
            except KurumiError as exc:
                embed = error_embed(exc.user_message, title="jogo da velha · erro na aposta")
            self.stop()
            await interaction.edit_original_response(embed=embed, view=self)
            return

        if all(self.board):
            self.finished = True
            self._disable_all()
            await interaction.response.defer()
            await self.bot.game_service.record_minigame_draw(
                self.player_x.id, self.player_o.id, "tictactoe"
            )
            embed = info_embed(
                f"❌ {self.player_x.mention} vs ⭕ {self.player_o.mention}\n\n"
                "empate! nenhuma moeda foi transferida.",
                title="jogo da velha · empate",
            )
            self.stop()
            await interaction.edit_original_response(embed=embed, view=self)
            return

        self.turn = "O" if self.turn == "X" else "X"
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    def _check_winner(self) -> str | None:
        for a, b, c in _TTT_WINS:
            if self.board[a] and self.board[a] == self.board[b] == self.board[c]:
                return self.board[a]
        return None

    def _disable_all(self) -> None:
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True

    async def on_timeout(self) -> None:
        if self.finished:
            return
        self.finished = True
        self._disable_all()
        if self.message is not None:
            with contextlib.suppress(discord.HTTPException):
                await self.message.edit(
                    embed=self.build_embed("partida encerrada por inatividade."),
                    view=self,
                )


class _TTTButton(discord.ui.Button[TicTacToeView]):
    def __init__(self, cell_idx: int) -> None:
        super().__init__(
            label="\u200b",
            style=discord.ButtonStyle.secondary,
            row=cell_idx // 3,
        )
        self.cell_idx = cell_idx

    async def callback(self, interaction: discord.Interaction) -> None:
        assert self.view is not None
        await self.view.make_move(interaction, self.cell_idx)


# ---------------------------------------------------------------------------
# 3. Rock-Paper-Scissors View (Solo vs Kurumi or PvP)
# ---------------------------------------------------------------------------


class RPSView(SafeView):
    def __init__(
        self,
        bot: KurumiBot,
        player_a: discord.Member,
        player_b: discord.Member | None = None,
    ) -> None:
        super().__init__(timeout=60.0)
        self.bot = bot
        self.player_a = player_a
        self.player_b = player_b
        self.choices: dict[int, str] = {}
        self.finished = False

    async def _pick(self, interaction: discord.Interaction, move: str) -> None:
        if self.finished:
            await interaction.response.defer()
            return
        allowed = {self.player_a.id} | ({self.player_b.id} if self.player_b else set())
        if interaction.user.id not in allowed:
            await interaction.response.send_message(
                embed=error_embed("você não faz parte desta partida."),
                ephemeral=True,
            )
            return

        if self.player_b is None:
            self.finished = True
            bot_move = random.choice(("pedra", "papel", "tesoura"))
            self._disable_all()
            await interaction.response.defer()
            if move == bot_move:
                await self.bot.game_service.record_minigame_draw(
                    self.player_a.id, None, "rps"
                )
                embed = info_embed(
                    f"você escolheu {_RPS_EMOJI[move]} `{move}` · kurumi escolheu {_RPS_EMOJI[bot_move]} `{bot_move}`\n\nempate!",
                    title="pedra, papel e tesoura · empate",
                )
            elif _RPS_BEATS[move] == bot_move:
                s = await self.bot.game_service.record_minigame_win(
                    self.player_a.id, "rps"
                )
                bonus = f" (`+{s.coins_awarded:,} moedas`)" if s.coins_awarded > 0 else ""
                embed = success_embed(
                    f"você escolheu {_RPS_EMOJI[move]} `{move}` · kurumi escolheu {_RPS_EMOJI[bot_move]} `{bot_move}`\n\n"
                    f"você venceu!{bonus}",
                    title="pedra, papel e tesoura · vitória",
                )
            else:
                await self.bot.game_service.record_minigame_loss(self.player_a.id, "rps")
                embed = error_embed(
                    f"você escolheu {_RPS_EMOJI[move]} `{move}` · kurumi escolheu {_RPS_EMOJI[bot_move]} `{bot_move}`\n\n"
                    "a kurumi venceu desta vez!",
                    title="pedra, papel e tesoura · derrota",
                )
            self.stop()
            await interaction.edit_original_response(embed=embed, view=self)
            return

        if interaction.user.id in self.choices:
            await interaction.response.send_message(
                embed=info_embed("você já fez sua escolha. aguarde o oponente."),
                ephemeral=True,
            )
            return

        self.choices[interaction.user.id] = move
        if len(self.choices) < 2:
            waiting = (
                self.player_b if interaction.user.id == self.player_a.id else self.player_a
            )
            await interaction.response.edit_message(
                embed=info_embed(
                    f"{interaction.user.mention} já escolheu! aguardando {waiting.mention}...",
                    title="pedra, papel e tesoura · pvp",
                ),
                view=self,
            )
            return

        self.finished = True
        self._disable_all()
        await interaction.response.defer()
        ma = self.choices[self.player_a.id]
        mb = self.choices[self.player_b.id]
        header = (
            f"{self.player_a.mention}: {_RPS_EMOJI[ma]} `{ma}`\n"
            f"{self.player_b.mention}: {_RPS_EMOJI[mb]} `{mb}`\n\n"
        )
        if ma == mb:
            await self.bot.game_service.record_minigame_draw(
                self.player_a.id, self.player_b.id, "rps"
            )
            embed = info_embed(header + "empate!", title="pedra, papel e tesoura · empate")
        else:
            winner, loser = (
                (self.player_a, self.player_b)
                if _RPS_BEATS[ma] == mb
                else (self.player_b, self.player_a)
            )
            s = await self.bot.game_service.record_minigame_win(
                winner.id, "rps", loser_id=loser.id
            )
            bonus = f" (`+{s.coins_awarded:,} moedas`)" if s.coins_awarded > 0 else ""
            embed = success_embed(
                header + f"🏆 {winner.mention} venceu!{bonus}",
                title="pedra, papel e tesoura · fim",
            )
        self.stop()
        await interaction.edit_original_response(embed=embed, view=self)

    def _disable_all(self) -> None:
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True

    @discord.ui.button(label="pedra", emoji="🪨", style=discord.ButtonStyle.secondary)
    async def btn_rock(self, interaction: discord.Interaction, _: discord.ui.Button[RPSView]) -> None:
        await self._pick(interaction, "pedra")

    @discord.ui.button(label="papel", emoji="📄", style=discord.ButtonStyle.secondary)
    async def btn_paper(self, interaction: discord.Interaction, _: discord.ui.Button[RPSView]) -> None:
        await self._pick(interaction, "papel")

    @discord.ui.button(label="tesoura", emoji="✂️", style=discord.ButtonStyle.secondary)
    async def btn_scissors(self, interaction: discord.Interaction, _: discord.ui.Button[RPSView]) -> None:
        await self._pick(interaction, "tesoura")

    async def on_timeout(self) -> None:
        if self.finished:
            return
        self.finished = True
        self._disable_all()
        if self.message is not None:
            with contextlib.suppress(discord.HTTPException):
                await self.message.edit(
                    embed=info_embed("partida encerrada por inatividade.", title="pedra, papel e tesoura"),
                    view=self,
                )


# ---------------------------------------------------------------------------
# 4. Hangman View (Solo with Modal Guessing)
# ---------------------------------------------------------------------------


class _HangmanGuessModal(SafeModal, title="chutar letra ou palavra"):
    guess_input: discord.ui.TextInput[discord.ui.Modal] = discord.ui.TextInput(
        label="digite 1 letra ou a palavra inteira",
        placeholder="ex: a  ou  estrela",
        min_length=1,
        max_length=24,
    )

    def __init__(self, view: HangmanView) -> None:
        super().__init__()
        self._view = view

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self._view.process_guess(interaction, str(self.guess_input.value))


class HangmanView(SafeView):
    def __init__(self, bot: KurumiBot, author_id: int, word: str) -> None:
        super().__init__(timeout=180.0)
        self.bot = bot
        self.author_id = author_id
        self.word = word.lower()
        self.guessed: set[str] = set()
        self.wrong: list[str] = []
        self.max_wrong = 6
        self.finished = False

    def _masked(self) -> str:
        return " ".join(ch if ch in self.guessed else "＿" for ch in self.word)

    def build_embed(self, footer_note: str | None = None) -> discord.Embed:
        hearts = "❤️" * (self.max_wrong - len(self.wrong)) + "🖤" * len(self.wrong)
        wrong_txt = ", ".join(self.wrong) if self.wrong else "nenhuma"
        lines = [
            f"palavra · `{self._masked()}` (`{len(self.word)}` letras)",
            f"vidas · {hearts}",
            f"erros · `{wrong_txt}`",
        ]
        if footer_note:
            lines.append("")
            lines.append(footer_note)
        return info_embed("\n".join(lines), title="jogo da forca")

    async def process_guess(self, interaction: discord.Interaction, raw: str) -> None:
        if self.finished:
            await interaction.response.defer()
            return
        text = raw.strip().lower()
        if not text.isalpha():
            await interaction.response.send_message(
                embed=error_embed("digite apenas letras sem espaços ou números."),
                ephemeral=True,
            )
            return

        if len(text) > 1:
            if text == self.word:
                self.guessed.update(self.word)
            else:
                self.wrong.append(text)
        else:
            if text in self.guessed or text in self.wrong:
                await interaction.response.send_message(
                    embed=info_embed(f"você já tentou a letra `{text}`."),
                    ephemeral=True,
                )
                return
            if text in self.word:
                self.guessed.add(text)
            else:
                self.wrong.append(text)

        if all(ch in self.guessed for ch in self.word):
            self.finished = True
            self._disable_all()
            await interaction.response.defer()
            s = await self.bot.game_service.record_minigame_win(self.author_id, "hangman")
            bonus = f" (`+{s.coins_awarded:,} moedas`)" if s.coins_awarded > 0 else ""
            embed = success_embed(
                f"você descobriu a palavra **{self.word}**!{bonus}",
                title="jogo da forca · vitória!",
            )
            self.stop()
            await interaction.edit_original_response(embed=embed, view=self)
            return

        if len(self.wrong) >= self.max_wrong:
            self.finished = True
            self._disable_all()
            await interaction.response.defer()
            await self.bot.game_service.record_minigame_loss(self.author_id, "hangman")
            embed = error_embed(
                f"suas vidas acabaram! a palavra era **{self.word}**.",
                title="jogo da forca · fim de jogo",
            )
            self.stop()
            await interaction.edit_original_response(embed=embed, view=self)
            return

        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    def _disable_all(self) -> None:
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True

    @discord.ui.button(label="chutar letra", emoji="🔤", style=discord.ButtonStyle.primary)
    async def btn_guess(self, interaction: discord.Interaction, _: discord.ui.Button[HangmanView]) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=error_embed("apenas quem iniciou esta partida pode jogar."),
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(_HangmanGuessModal(self))

    @discord.ui.button(label="desistir", emoji="🏳️", style=discord.ButtonStyle.danger)
    async def btn_giveup(self, interaction: discord.Interaction, _: discord.ui.Button[HangmanView]) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=error_embed("apenas quem iniciou esta partida pode desistir."),
                ephemeral=True,
            )
            return
        if self.finished:
            await interaction.response.defer()
            return
        self.finished = True
        self._disable_all()
        await interaction.response.defer()
        await self.bot.game_service.record_minigame_loss(self.author_id, "hangman")
        self.stop()
        await interaction.edit_original_response(
            embed=error_embed(f"você desistiu! a palavra era **{self.word}**.", title="jogo da forca"),
            view=self,
        )


# ---------------------------------------------------------------------------
# 5. 2048 View (Solo 4x4)
# ---------------------------------------------------------------------------


def _slide_row_left(row: list[int]) -> tuple[list[int], int]:
    nums = [n for n in row if n != 0]
    merged: list[int] = []
    gained = 0
    i = 0
    while i < len(nums):
        if i + 1 < len(nums) and nums[i] == nums[i + 1]:
            val = nums[i] * 2
            merged.append(val)
            gained += val
            i += 2
        else:
            merged.append(nums[i])
            i += 1
    merged.extend([0] * (4 - len(merged)))
    return merged, gained


class Game2048View(SafeView):
    def __init__(self, bot: KurumiBot, author_id: int) -> None:
        super().__init__(timeout=180.0)
        self.bot = bot
        self.author_id = author_id
        self.grid: list[list[int]] = [[0] * 4 for _ in range(4)]
        self.score = 0
        self.finished = False
        self._spawn()
        self._spawn()

    def _spawn(self) -> None:
        empty = [(r, c) for r in range(4) for c in range(4) if self.grid[r][c] == 0]
        if empty:
            r, c = random.choice(empty)
            self.grid[r][c] = 4 if random.random() < 0.1 else 2

    def _can_move(self) -> bool:
        for r in range(4):
            for c in range(4):
                v = self.grid[r][c]
                if v == 0:
                    return True
                if r + 1 < 4 and self.grid[r + 1][c] == v:
                    return True
                if c + 1 < 4 and self.grid[r][c + 1] == v:
                    return True
        return False

    def _move(self, direction: str) -> bool:
        old = [row[:] for row in self.grid]
        gained_total = 0

        if direction == "left":
            for r in range(4):
                self.grid[r], g = _slide_row_left(self.grid[r])
                gained_total += g
        elif direction == "right":
            for r in range(4):
                rev, g = _slide_row_left(list(reversed(self.grid[r])))
                self.grid[r] = list(reversed(rev))
                gained_total += g
        elif direction == "up":
            for c in range(4):
                col = [self.grid[r][c] for r in range(4)]
                new_col, g = _slide_row_left(col)
                for r in range(4):
                    self.grid[r][c] = new_col[r]
                gained_total += g
        elif direction == "down":
            for c in range(4):
                col = [self.grid[r][c] for r in range(3, -1, -1)]
                new_col, g = _slide_row_left(col)
                new_col.reverse()
                for r in range(4):
                    self.grid[r][c] = new_col[r]
                gained_total += g

        self.score += gained_total
        changed = self.grid != old
        if changed:
            self._spawn()
        return changed

    def build_embed(self, status: str | None = None) -> discord.Embed:
        rows = [
            " ".join(f"{val:^4}" if val else "  · " for val in row)
            for row in self.grid
        ]
        board_txt = "```\n" + "\n".join(rows) + "\n```"
        extra = f"\n{status}" if status else ""
        return info_embed(
            f"pontuação · `{self.score:,}`{board_txt}{extra}",
            title="2048",
        )

    async def _handle_dir(self, interaction: discord.Interaction, direction: str) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=error_embed("apenas quem iniciou este 2048 pode jogar."),
                ephemeral=True,
            )
            return
        if self.finished:
            await interaction.response.defer()
            return

        self._move(direction)
        reached_2048 = any(val >= 2048 for row in self.grid for val in row)
        if reached_2048:
            self.finished = True
            self._disable_all()
            await interaction.response.defer()
            s = await self.bot.game_service.record_minigame_win(
                self.author_id, "2048", score=self.score
            )
            bonus = f" (`+{s.coins_awarded:,} moedas`)" if s.coins_awarded > 0 else ""
            self.stop()
            await interaction.edit_original_response(
                embed=self.build_embed(f"🏆 você alcançou 2048!{bonus}"),
                view=self,
            )
            return

        if not self._can_move():
            self.finished = True
            self._disable_all()
            await interaction.response.defer()
            if self.score >= 500:
                s = await self.bot.game_service.record_minigame_win(
                    self.author_id, "2048", score=self.score
                )
                bonus = f" (`+{s.coins_awarded:,} moedas`)" if s.coins_awarded > 0 else ""
                note = f"fim de jogo! ótima pontuação (`{self.score:,}`)!{bonus}"
            else:
                await self.bot.game_service.record_minigame_loss(
                    self.author_id, "2048", score=self.score
                )
                note = "sem movimentos disponíveis! fim de jogo."
            self.stop()
            await interaction.edit_original_response(
                embed=self.build_embed(note), view=self
            )
            return

        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    def _disable_all(self) -> None:
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True

    @discord.ui.button(emoji="⬅️", style=discord.ButtonStyle.primary, row=0)
    async def btn_left(self, interaction: discord.Interaction, _: discord.ui.Button[Game2048View]) -> None:
        await self._handle_dir(interaction, "left")

    @discord.ui.button(emoji="⬆️", style=discord.ButtonStyle.primary, row=0)
    async def btn_up(self, interaction: discord.Interaction, _: discord.ui.Button[Game2048View]) -> None:
        await self._handle_dir(interaction, "up")

    @discord.ui.button(emoji="⬇️", style=discord.ButtonStyle.primary, row=0)
    async def btn_down(self, interaction: discord.Interaction, _: discord.ui.Button[Game2048View]) -> None:
        await self._handle_dir(interaction, "down")

    @discord.ui.button(emoji="➡️", style=discord.ButtonStyle.primary, row=0)
    async def btn_right(self, interaction: discord.Interaction, _: discord.ui.Button[Game2048View]) -> None:
        await self._handle_dir(interaction, "right")

    @discord.ui.button(label="encerrar", style=discord.ButtonStyle.danger, row=0)
    async def btn_stop(self, interaction: discord.Interaction, _: discord.ui.Button[Game2048View]) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=error_embed("apenas quem iniciou este 2048 pode encerrar."),
                ephemeral=True,
            )
            return
        if self.finished:
            await interaction.response.defer()
            return
        self.finished = True
        self._disable_all()
        await interaction.response.defer()
        await self.bot.game_service.record_minigame_loss(
            self.author_id, "2048", score=self.score
        )
        self.stop()
        await interaction.edit_original_response(
            embed=self.build_embed("partida encerrada."), view=self
        )


# ---------------------------------------------------------------------------
# 6. Minesweeper 5x5 View (25 Discord Buttons)
# ---------------------------------------------------------------------------


class MinesweeperView(SafeView):
    def __init__(self, bot: KurumiBot, author_id: int, num_mines: int = 4) -> None:
        super().__init__(timeout=180.0)
        self.bot = bot
        self.author_id = author_id
        self.num_mines = num_mines
        self.mines: set[tuple[int, int]] = set()
        self.revealed: set[tuple[int, int]] = set()
        self.finished = False

        for r in range(5):
            for c in range(5):
                self.add_item(_MineButton(r, c))

    def _place_mines(self, safe_r: int, safe_c: int) -> None:
        coords = [(r, c) for r in range(5) for c in range(5) if (r, c) != (safe_r, safe_c)]
        self.mines = set(random.sample(coords, self.num_mines))

    def _adj_mines(self, r: int, c: int) -> int:
        count = 0
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                if dr == 0 and dc == 0:
                    continue
                if (r + dr, c + dc) in self.mines:
                    count += 1
        return count

    def _flood_reveal(self, start_r: int, start_c: int) -> None:
        stack = [(start_r, start_c)]
        while stack:
            r, c = stack.pop()
            if (r, c) in self.revealed or (r, c) in self.mines:
                continue
            self.revealed.add((r, c))
            if self._adj_mines(r, c) == 0:
                for dr in (-1, 0, 1):
                    for dc in (-1, 0, 1):
                        nr, nc = r + dr, c + dc
                        if 0 <= nr < 5 and 0 <= nc < 5 and (nr, nc) not in self.revealed:
                            stack.append((nr, nc))

    def _sync_buttons(self, *, reveal_mines: bool = False) -> None:
        for child in self.children:
            if not isinstance(child, _MineButton):
                continue
            pos = (child.r, child.c)
            if reveal_mines and pos in self.mines:
                child.label = "💣"
                child.style = discord.ButtonStyle.danger
                child.disabled = True
            elif pos in self.revealed:
                adj = self._adj_mines(child.r, child.c)
                child.label = str(adj) if adj > 0 else "·"
                child.style = discord.ButtonStyle.success if adj == 0 else discord.ButtonStyle.primary
                child.disabled = True
            elif reveal_mines:
                child.disabled = True

    async def click_cell(self, interaction: discord.Interaction, r: int, c: int) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=error_embed("apenas quem iniciou este campo minado pode jogar."),
                ephemeral=True,
            )
            return
        if self.finished:
            await interaction.response.defer()
            return

        if not self.mines:
            self._place_mines(r, c)

        if (r, c) in self.mines:
            self.finished = True
            self._sync_buttons(reveal_mines=True)
            await interaction.response.defer()
            await self.bot.game_service.record_minigame_loss(self.author_id, "minesweeper")
            self.stop()
            await interaction.edit_original_response(
                embed=error_embed("boom! 💥 você pisou em uma mina!", title="campo minado · fim de jogo"),
                view=self,
            )
            return

        self._flood_reveal(r, c)
        safe_total = 25 - self.num_mines
        if len(self.revealed) >= safe_total:
            self.finished = True
            self._sync_buttons(reveal_mines=True)
            await interaction.response.defer()
            s = await self.bot.game_service.record_minigame_win(
                self.author_id, "minesweeper", score=safe_total
            )
            bonus = f" (`+{s.coins_awarded:,} moedas`)" if s.coins_awarded > 0 else ""
            self.stop()
            await interaction.edit_original_response(
                embed=success_embed(
                    f"🏆 você limpou todas as `{safe_total}` casas seguras!{bonus}",
                    title="campo minado · vitória!",
                ),
                view=self,
            )
            return

        self._sync_buttons(reveal_mines=False)
        await interaction.response.edit_message(
            embed=info_embed(
                f"minas escondidas · `{self.num_mines}` · casas abertas · `{len(self.revealed)}/{safe_total}`",
                title="campo minado 5×5",
            ),
            view=self,
        )


class _MineButton(discord.ui.Button[MinesweeperView]):
    def __init__(self, r: int, c: int) -> None:
        super().__init__(
            label="\u200b",
            style=discord.ButtonStyle.secondary,
            row=r,
        )
        self.r = r
        self.c = c

    async def callback(self, interaction: discord.Interaction) -> None:
        assert self.view is not None
        await self.view.click_cell(interaction, self.r, self.c)


# ---------------------------------------------------------------------------
# 7. Word Scramble Channel Race View
# ---------------------------------------------------------------------------


class _ScrambleModal(SafeModal, title="descobrir palavra embaralhada"):
    answer: discord.ui.TextInput[discord.ui.Modal] = discord.ui.TextInput(
        label="qual é a palavra?",
        placeholder="digite a palavra correta...",
        min_length=1,
        max_length=32,
    )

    def __init__(self, view: ScrambleView) -> None:
        super().__init__()
        self._view = view

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self._view.submit_answer(interaction, str(self.answer.value))


class ScrambleView(SafeView):
    def __init__(self, bot: KurumiBot, word: str, scrambled: str) -> None:
        super().__init__(timeout=30.0)
        self.bot = bot
        self.word = word.lower()
        self.scrambled = scrambled
        self.solved = False

    async def submit_answer(self, interaction: discord.Interaction, guess: str) -> None:
        if self.solved:
            await interaction.response.send_message(
                embed=info_embed("alguém já acertou esta palavra!"),
                ephemeral=True,
            )
            return

        if guess.strip().lower() != self.word:
            await interaction.response.send_message(
                embed=error_embed(f"`{guess.strip().lower()}` não é a palavra certa. tente novamente!"),
                ephemeral=True,
            )
            return

        self.solved = True
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True
        await interaction.response.defer()
        s = await self.bot.game_service.record_minigame_win(
            interaction.user.id, "scramble"
        )
        bonus = f" (`+{s.coins_awarded:,} moedas`)" if s.coins_awarded > 0 else ""
        self.stop()
        await interaction.edit_original_response(
            embed=success_embed(
                f"🏆 {interaction.user.mention} desembaralhou **{self.word}** primeiro!{bonus}",
                title="embaralhar · resolvido!",
            ),
            view=self,
        )

    @discord.ui.button(label="responder", emoji="⚡", style=discord.ButtonStyle.success)
    async def btn_answer(self, interaction: discord.Interaction, _: discord.ui.Button[ScrambleView]) -> None:
        if self.solved:
            await interaction.response.defer()
            return
        await interaction.response.send_modal(_ScrambleModal(self))

    async def on_timeout(self) -> None:
        if self.solved:
            return
        self.solved = True
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True
        if self.message is not None:
            with contextlib.suppress(discord.HTTPException):
                await self.message.edit(
                    embed=error_embed(
                        f"tempo esgotado! a palavra era **{self.word}**.",
                        title="embaralhar · encerrado",
                    ),
                    view=self,
                )


# ---------------------------------------------------------------------------
# 8. Living Events: Treasure Chest & Cooperative Raid Boss Views
# ---------------------------------------------------------------------------


class TreasureChestView(SafeView):
    def __init__(self, bot: KurumiBot) -> None:
        super().__init__(timeout=60.0)
        self.bot = bot
        self.drop_id = f"chest_{uuid.uuid4().hex[:10]}"
        self.claimed = False

    @discord.ui.button(label="abrir baú", emoji="🎁", style=discord.ButtonStyle.success)
    async def btn_claim(self, interaction: discord.Interaction, btn: discord.ui.Button[TreasureChestView]) -> None:
        if self.claimed:
            await interaction.response.send_message(
                embed=error_embed("este baú já foi aberto!"),
                ephemeral=True,
            )
            return
        await interaction.response.defer()
        try:
            reward = await self.bot.game_service.claim_treasure_chest(
                interaction.user.id, self.drop_id
            )
        except KurumiError as exc:
            await interaction.followup.send(
                embed=error_embed(exc.user_message),
                ephemeral=True,
            )
            return

        self.claimed = True
        btn.disabled = True
        item_txt = f" + `1x {reward.item_name}`" if reward.item_name else ""
        self.stop()
        await interaction.edit_original_response(
            embed=success_embed(
                f"🎁 {interaction.user.mention} abriu o baú misterioso e recebeu **`+{reward.coins:,} moedas`**{item_txt}!",
                title="baú do tesouro · resgatado",
            ),
            view=self,
        )

    async def on_timeout(self) -> None:
        if self.claimed:
            return
        self.claimed = True
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True
        if self.message is not None:
            with contextlib.suppress(discord.HTTPException):
                await self.message.edit(
                    embed=info_embed("o baú desapareceu na neblina antes de ser aberto...", title="baú do tesouro"),
                    view=self,
                )


RAID_BOSS_CARD_FILENAME = "kurumi-raid-boss.png"
RAID_BOSS_RENDER_THROTTLE_SECONDS = 2.0


class RaidBossView(SafeView):
    def __init__(
        self,
        bot: KurumiBot,
        *,
        guild_id: int,
        channel_id: int,
        boss_name: str,
        max_hp: int,
    ) -> None:
        super().__init__(timeout=90.0)
        self.bot = bot
        self.guild_id = guild_id
        self.channel_id = channel_id
        self.boss_name = boss_name
        self.max_hp = max_hp
        self.current_hp = max_hp
        self.damage_by_user: dict[int, int] = {}
        self._attacker_names: dict[int, str] = {}
        self._last_hit: dict[int, float] = {}
        self._last_card_render_at: float = 0.0
        self.settled = False

    def build_card_data(
        self,
        *,
        status: str = "active",
        last_action: str = "",
    ) -> RaidBossCardData:
        top = sorted(self.damage_by_user.items(), key=lambda kv: -kv[1])[:3]
        top_named = [
            (self._attacker_names.get(uid, f"membro {uid}"), dmg)
            for uid, dmg in top
        ]
        return RaidBossCardData(
            boss_name=self.boss_name,
            current_hp=self.current_hp,
            max_hp=self.max_hp,
            attackers_count=len(self.damage_by_user),
            top_attackers=top_named,
            status=status,
            last_action=last_action,
        )

    async def render_card_file(
        self,
        *,
        status: str = "active",
        last_action: str = "",
    ) -> discord.File:
        buf = await asyncio.to_thread(
            render_raid_boss_card,
            self.build_card_data(status=status, last_action=last_action),
        )
        return discord.File(fp=buf, filename=RAID_BOSS_CARD_FILENAME)

    def build_embed(
        self,
        last_action: str | None = None,
        *,
        with_image: bool = True,
    ) -> discord.Embed:
        bar = _hp_bar(self.current_hp, self.max_hp)
        top = sorted(self.damage_by_user.items(), key=lambda kv: -kv[1])[:5]
        dmg_lines = (
            "\n".join(f"· <@{uid}> — `{dmg} dano`" for uid, dmg in top)
            if top
            else "nenhum ataque ainda — clique em **atacar**!"
        )
        action_txt = f"\n\n⚔️ {last_action}" if last_action else ""
        embed = info_embed(
            f"chefe · **{self.boss_name}**\n"
            f"hp · `{bar}` `{self.current_hp}/{self.max_hp}`\n\n"
            f"**atacantes ({len(self.damage_by_user)})**\n{dmg_lines}{action_txt}",
            title="raid boss cooperativo!",
            footer="todos que atacarem dividem o tesouro quando o chefe cair!",
        )
        if with_image:
            embed.set_image(url=f"attachment://{RAID_BOSS_CARD_FILENAME}")
        return embed

    @discord.ui.button(label="atacar", emoji="⚔️", style=discord.ButtonStyle.danger)
    async def btn_attack(
        self, interaction: discord.Interaction, _: discord.ui.Button[RaidBossView]
    ) -> None:
        if self.settled:
            await interaction.response.defer()
            return

        uid = interaction.user.id
        now = time.monotonic()
        last = self._last_hit.get(uid, 0.0)
        if now - last < 4.0:
            rem = 4.0 - (now - last)
            await interaction.response.send_message(
                embed=error_embed(f"recupere o fôlego! aguarde `{rem:.1f}s` para atacar novamente."),
                ephemeral=True,
            )
            return
        self._last_hit[uid] = now
        display_name = getattr(interaction.user, "display_name", f"membro {uid}")
        self._attacker_names[uid] = display_name
        await interaction.response.defer()

        active_pet = await self.bot.pet_repo.get_active_pet(uid)
        if self.settled:
            return
        if active_pet is not None:
            base_dmg = max(16, active_pet.total_atk + random.randint(6, 18))
            pet_label = active_pet.nickname or active_pet.species_id
            action = f"{interaction.user.mention} atacou com **{pet_label}** causando `{base_dmg}` de dano!"
            card_action = f"{display_name} atacou com {pet_label} causando {base_dmg} de dano!"
        else:
            base_dmg = random.randint(14, 24)
            action = f"{interaction.user.mention} causou `{base_dmg}` de dano!"
            card_action = f"{display_name} causou {base_dmg} de dano!"

        dealt = min(self.current_hp, base_dmg)
        self.current_hp = max(0, self.current_hp - dealt)
        self.damage_by_user[uid] = self.damage_by_user.get(uid, 0) + dealt

        if self.current_hp <= 0:
            await self._finish(interaction, defeated=True, last_action=card_action)
            return

        render_now = time.monotonic()
        if render_now - self._last_card_render_at >= RAID_BOSS_RENDER_THROTTLE_SECONDS:
            self._last_card_render_at = render_now
            card_file = await self.render_card_file(status="active", last_action=card_action)
            await interaction.edit_original_response(
                embed=self.build_embed(action, with_image=True),
                attachments=[card_file],
                view=self,
            )
        else:
            await interaction.edit_original_response(
                embed=self.build_embed(action, with_image=True),
                view=self,
            )

    async def _finish(
        self,
        interaction: discord.Interaction | None,
        *,
        defeated: bool,
        last_action: str = "",
    ) -> None:
        if self.settled:
            return
        self.settled = True
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True
        self.stop()

        settlement = await self.bot.game_service.settle_raid_boss(
            guild_id=self.guild_id,
            channel_id=self.channel_id,
            boss_name=self.boss_name,
            max_hp=self.max_hp,
            damage_by_user=self.damage_by_user,
            defeated=defeated,
        )

        final_status = "defeated" if defeated else "escaped"
        card_file = await self.render_card_file(status=final_status, last_action=last_action)

        if defeated:
            lines = [
                f"🏆 **{self.boss_name}** foi derrotado pela comunidade!\n"
            ]
            for p in settlement.payouts[:10]:
                mvp_tag = " 👑" if p.is_mvp else ""
                item_tag = f" + `1x {p.item_name}`" if p.item_name else ""
                lines.append(
                    f"· <@{p.user_id}>{mvp_tag} — `{p.damage} dano` → **`+{p.coins:,} moedas`**{item_tag}"
                )
            embed = success_embed("\n".join(lines), title="raid boss derrotado!")
        else:
            embed = error_embed(
                f"**{self.boss_name}** fugiu com `{self.current_hp}/{self.max_hp} hp` restantes!",
                title="raid boss escapou",
            )
        embed.set_image(url=f"attachment://{RAID_BOSS_CARD_FILENAME}")

        if interaction is not None:
            await interaction.edit_original_response(
                embed=embed, attachments=[card_file], view=self
            )
        elif self.message is not None:
            with contextlib.suppress(discord.HTTPException):
                await self.message.edit(embed=embed, attachments=[card_file], view=self)

    async def on_timeout(self) -> None:
        if not self.settled:
            await self._finish(None, defeated=False)


# ---------------------------------------------------------------------------
# 9. Games Cog
# ---------------------------------------------------------------------------


class Games(commands.Cog):
    """Phase 5: /jogo minigames, /trivia, fun utilities, and living chat drops/raid bosses."""

    jogo = app_commands.Group(
        name="jogo",
        description="minigames interativos e competitivos da kurumi.",
        guild_only=True,
    )

    def __init__(self, bot: KurumiBot) -> None:
        self.bot = bot
        self._msg_counts: dict[int, int] = {}
        self._last_drop_at: dict[int, float] = {}

    async def spawn_treasure_chest(self, channel: discord.abc.Messageable) -> discord.Message:
        view = TreasureChestView(self.bot)
        embed = info_embed(
            "um **baú misterioso** apareceu no chat! clique primeiro para abrir e ganhar moedas + material raro.",
            title="✨ baú do tesouro apareceu!",
        )
        msg = await channel.send(embed=embed, view=view)
        view.message = msg
        return msg

    async def spawn_raid_boss(
        self, channel: discord.TextChannel, *, guild_id: int
    ) -> discord.Message:
        boss_name, max_hp = self.bot.game_service.pick_raid_boss()
        view = RaidBossView(
            self.bot,
            guild_id=guild_id,
            channel_id=channel.id,
            boss_name=boss_name,
            max_hp=max_hp,
        )
        card_file = await view.render_card_file(status="active")
        view._last_card_render_at = time.monotonic()
        msg = await channel.send(
            embed=view.build_embed(with_image=True),
            file=card_file,
            view=view,
        )
        view.message = msg
        return msg

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if (
            message.guild is None
            or message.author.bot
            or message.webhook_id is not None
            or not isinstance(message.channel, discord.TextChannel)
        ):
            return

        gid = message.guild.id
        self._msg_counts[gid] = self._msg_counts.get(gid, 0) + 1
        if self._msg_counts[gid] < 90:
            return

        now = time.monotonic()
        if now - self._last_drop_at.get(gid, 0.0) < 1800.0:
            return

        self._msg_counts[gid] = 0
        self._last_drop_at[gid] = now
        with contextlib.suppress(discord.Forbidden, discord.HTTPException):
            if random.random() < 0.35:
                await self.spawn_raid_boss(message.channel, guild_id=gid)
            else:
                await self.spawn_treasure_chest(message.channel)

    @jogo.command(name="velha", description="desafie outro membro para um jogo da velha 3x3.")
    @app_commands.describe(
        oponente="membro que você quer desafiar",
        aposta="moedas apostadas por cada jogador (opcional)",
    )
    async def jogo_velha(
        self,
        interaction: discord.Interaction,
        oponente: discord.Member,
        aposta: app_commands.Range[int, 0, 50000] = 0,
    ) -> None:
        assert isinstance(interaction.user, discord.Member)
        if oponente.bot or oponente.id == interaction.user.id:
            await interaction.response.send_message(
                embed=error_embed("escolha outro membro humano para jogar."),
                ephemeral=True,
            )
            return

        if aposta > 0:
            await interaction.response.defer(thinking=True)
            w1 = await self.bot.economy_repo.get_wallet(interaction.user.id)
            w2 = await self.bot.economy_repo.get_wallet(oponente.id)
            if w1.wallet_balance < aposta:
                await interaction.followup.send(
                    embed=error_embed("você não tem moedas suficientes na carteira para esta aposta."),
                )
                return
            if w2.wallet_balance < aposta:
                await interaction.followup.send(
                    embed=error_embed(f"{oponente.mention} não tem moedas suficientes na carteira para esta aposta."),
                )
                return
            view = TicTacToeView(self.bot, interaction.user, oponente, wager=aposta)
            view.message = await interaction.followup.send(
                embed=view.build_embed(), view=view, wait=True
            )
            return

        view = TicTacToeView(self.bot, interaction.user, oponente, wager=aposta)
        await interaction.response.send_message(embed=view.build_embed(), view=view)
        view.message = await interaction.original_response()

    @jogo.command(name="ppt", description="jogue pedra, papel e tesoura contra a kurumi ou outro membro.")
    @app_commands.describe(oponente="membro para desafiar (deixe vazio para jogar contra a kurumi)")
    async def jogo_ppt(
        self,
        interaction: discord.Interaction,
        oponente: discord.Member | None = None,
    ) -> None:
        assert isinstance(interaction.user, discord.Member)
        if oponente is not None and (oponente.bot or oponente.id == interaction.user.id):
            await interaction.response.send_message(
                embed=error_embed("escolha outro membro humano ou deixe vazio para enfrentar a kurumi."),
                ephemeral=True,
            )
            return

        view = RPSView(self.bot, interaction.user, oponente)
        if oponente is None:
            desc = f"{interaction.user.mention}, faça sua escolha contra a kurumi!"
        else:
            desc = f"{interaction.user.mention} vs {oponente.mention} — escolham em segredo!"
        await interaction.response.send_message(
            embed=info_embed(desc, title="pedra, papel e tesoura"), view=view
        )
        view.message = await interaction.original_response()

    @jogo.command(name="forca", description="jogue uma partida solo do jogo da forca.")
    async def jogo_forca(self, interaction: discord.Interaction) -> None:
        word = self.bot.game_service.pick_word()
        view = HangmanView(self.bot, interaction.user.id, word)
        await interaction.response.send_message(embed=view.build_embed(), view=view)
        view.message = await interaction.original_response()

    @jogo.command(name="2048", description="jogue 2048 interativo com botões direcionais.")
    async def jogo_2048(self, interaction: discord.Interaction) -> None:
        view = Game2048View(self.bot, interaction.user.id)
        await interaction.response.send_message(embed=view.build_embed(), view=view)
        view.message = await interaction.original_response()

    @jogo.command(name="campo-minado", description="jogue campo minado 5x5 com botões do discord.")
    async def jogo_minesweeper(self, interaction: discord.Interaction) -> None:
        view = MinesweeperView(self.bot, interaction.user.id, num_mines=4)
        await interaction.response.send_message(
            embed=info_embed(
                "minas escondidas · `4` · clique nos botões para revelar casas seguras!",
                title="campo minado 5×5",
            ),
            view=view,
        )
        view.message = await interaction.original_response()

    @jogo.command(name="embaralhar", description="inicia uma corrida de palavra embaralhada no canal!")
    async def jogo_scramble(self, interaction: discord.Interaction) -> None:
        word = self.bot.game_service.pick_word()
        scrambled = scramble_word(word)
        view = ScrambleView(self.bot, word, scrambled)
        await interaction.response.send_message(
            embed=info_embed(
                f"quem desembaralhar primeiro ganha moedas!\n\npalavra · **`{scrambled}`** (`{len(word)}` letras)",
                title="corrida · palavra embaralhada",
                footer="30 segundos para responder!",
            ),
            view=view,
        )
        view.message = await interaction.original_response()

    @app_commands.command(name="trivia", description="responda uma pergunta de trivia em 20s e acumule sequência!")
    @app_commands.choices(
        categoria=[
            app_commands.Choice(name="anime", value="anime"),
            app_commands.Choice(name="games", value="games"),
            app_commands.Choice(name="geral", value="geral"),
            app_commands.Choice(name="ciência", value="ciencia"),
        ]
    )
    @app_commands.guild_only()
    async def trivia(
        self,
        interaction: discord.Interaction,
        categoria: app_commands.Choice[str] | None = None,
    ) -> None:
        cat = categoria.value if categoria is not None else None
        q = self.bot.game_service.pick_trivia_question(cat)
        view = TriviaView(self.bot, interaction.user.id, q)
        cat_label = _CATEGORY_LABELS.get(q.category, q.category)
        embed = info_embed(
            f"**{q.question}**",
            title=f"trivia · {cat_label}",
            footer="você tem 20 segundos para escolher a resposta correta!",
        )
        await interaction.response.send_message(embed=embed, view=view)
        view.message = await interaction.original_response()

    @app_commands.command(name="8ball", description="faça uma pergunta à bola 8 mágica da kurumi.")
    @app_commands.describe(pergunta="sua pergunta para a bola 8")
    async def cmd_8ball(self, interaction: discord.Interaction, pergunta: str) -> None:
        answer = eight_ball(pergunta)
        await interaction.response.send_message(
            embed=info_embed(
                f"pergunta · *{pergunta.strip().lower()}*\n\n🎱 **{answer}**",
                title="bola 8 mágica",
            )
        )

    @app_commands.command(name="escolher", description="deixa a kurumi escolher aleatoriamente entre várias opções.")
    @app_commands.describe(opcoes="opções separadas por vírgula (ex: pizza, sushi, hambúrguer)")
    async def cmd_escolher(self, interaction: discord.Interaction, opcoes: str) -> None:
        chosen, all_opts = pick_choice(opcoes)
        await interaction.response.send_message(
            embed=info_embed(
                f"opções · `{' · '.join(all_opts)}`\n\n🎲 eu escolho: **{chosen.lower()}**!",
                title="escolha aleatória",
            )
        )

    @app_commands.command(name="rolar", description="rola dados no formato rpg (ex: 1d20, 2d6+3).")
    @app_commands.describe(dados="expressão de dados (ex: 1d20, 3d6+2)")
    async def cmd_rolar(self, interaction: discord.Interaction, dados: str = "1d20") -> None:
        res = roll_dice(dados)
        rolls_str = ", ".join(str(r) for r in res.rolls)
        mod_str = f" ({res.modifier:+d})" if res.modifier != 0 else ""
        await interaction.response.send_message(
            embed=info_embed(
                f"expressão · `{res.expression}`\n"
                f"rolagens · `[{rolls_str}]`{mod_str}\n"
                f"total · **`{res.total}`**",
                title="🎲 rolagem de dados",
            )
        )


async def setup(bot: KurumiBot) -> None:
    await bot.add_cog(Games(bot))
