from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from kurumi.services.leveling_service import xp_for_next_level
from kurumi.ui.embeds import info_embed

if TYPE_CHECKING:
    from kurumi.core.bot import KurumiBot


def _progress_bar(xp: int, xp_next: int, width: int = 12) -> str:
    ratio = min(1.0, max(0.0, xp / max(1, xp_next)))
    filled = round(ratio * width)
    return "█" * filled + "░" * (width - filled)


class Leveling(commands.Cog):
    """Chat XP, /rank, and /leaderboard (respecting Kira coexistence flags)."""

    def __init__(self, bot: KurumiBot) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if (
            message.guild is None
            or message.author.bot
            or message.webhook_id is not None
            or message.is_system()
        ):
            return

        settings = await self.bot.guild_repo.get(message.guild.id)
        if not settings.feature_chat_xp_enabled:
            return

        result = await self.bot.leveling_service.award_chat_xp(message.author.id)
        if result is None or not result.leveled_up:
            return

        if settings.levelup_channel_id:
            ch = message.guild.get_channel(settings.levelup_channel_id)
            if isinstance(ch, discord.TextChannel):
                embed = info_embed(
                    f"{message.author.mention} alcançou o **nível {result.new_level}**!\n"
                    f"bônus · `+{result.coins_bonus:,} moedas` · próximo nível · `{result.xp_next} xp`",
                    title="subiu de nível",
                    footer=message.guild.name.lower(),
                )
                embed.set_thumbnail(url=message.author.display_avatar.url)
                with contextlib.suppress(discord.Forbidden, discord.HTTPException):
                    await ch.send(embed=embed)

    @app_commands.command(name="rank", description="exibe o nível, xp e posição no ranking de um membro.")
    @app_commands.describe(membro="membro para consultar o rank (opcional)")
    @app_commands.guild_only()
    async def rank(
        self,
        interaction: discord.Interaction,
        membro: discord.Member | None = None,
    ) -> None:
        assert interaction.guild is not None
        target = membro or interaction.user
        prog = await self.bot.user_repo.get_progression(target.id)
        rank_pos = await self.bot.user_repo.get_xp_rank(target.id)
        xp_next = xp_for_next_level(prog.level)
        bar = _progress_bar(prog.xp, xp_next)
        rank_label = f"#{rank_pos}" if rank_pos is not None else "sem posição"

        embed = info_embed(
            "\n".join(
                [
                    f"nível · `{prog.level}` · ranking · `{rank_label}`",
                    f"progresso · `{bar}` `{prog.xp}/{xp_next} xp`",
                    f"mensagens · `{prog.messages_count}`",
                ]
            ),
            title=f"rank · {target.display_name.lower()}",
            footer=interaction.guild.name.lower(),
        )
        embed.set_thumbnail(url=target.display_avatar.url)
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="leaderboard", description="exibe o top 10 do servidor por nível, moedas ou trivia.")
    @app_commands.choices(
        categoria=[
            app_commands.Choice(name="nível / xp", value="xp"),
            app_commands.Choice(name="moedas", value="coins"),
            app_commands.Choice(name="trivia", value="trivia"),
        ]
    )
    @app_commands.guild_only()
    async def leaderboard(
        self,
        interaction: discord.Interaction,
        categoria: app_commands.Choice[str] | None = None,
    ) -> None:
        assert interaction.guild is not None
        cat = categoria.value if categoria is not None else "xp"

        if cat == "coins":
            rows = await self.bot.economy_repo.get_wealth_leaderboard(limit=10)
            if not rows:
                await interaction.response.send_message(
                    embed=info_embed("ainda não há membros com moedas registradas.", title="ranking · moedas"),
                    ephemeral=True,
                )
                return
            lines = [
                f"`#{idx:02d}` · <@{w.user_id}> — `{w.net_worth:,} moedas` (carteira `{w.wallet_balance:,}` · banco `{w.bank_balance:,}`)"
                for idx, w in enumerate(rows, start=1)
            ]
            title = f"ranking de moedas · {interaction.guild.name.lower()}"
        elif cat == "trivia":
            rows = await self.bot.game_repo.get_game_leaderboard("trivia", limit=10)
            if not rows:
                await interaction.response.send_message(
                    embed=info_embed("ainda não há acertos de trivia registrados.", title="ranking · trivia"),
                    ephemeral=True,
                )
                return
            lines = [
                f"`#{idx:02d}` · <@{g.user_id}> — `{g.wins}` acertos · melhor sequência `{g.best_streak}`"
                for idx, g in enumerate(rows, start=1)
            ]
            title = f"ranking de trivia · {interaction.guild.name.lower()}"
        else:
            rows = await self.bot.user_repo.get_xp_leaderboard(limit=10)
            if not rows:
                await interaction.response.send_message(
                    embed=info_embed("ainda não há membros com xp registrado.", title="ranking · xp"),
                    ephemeral=True,
                )
                return
            lines = [
                f"`#{idx:02d}` · <@{p.user_id}> — nv. `{p.level}` · `{p.xp}/{xp_for_next_level(p.level)} xp`"
                for idx, p in enumerate(rows, start=1)
            ]
            title = f"ranking de xp · {interaction.guild.name.lower()}"

        await interaction.response.send_message(
            embed=info_embed("\n".join(lines), title=title, footer=interaction.guild.name.lower())
        )


async def setup(bot: KurumiBot) -> None:
    await bot.add_cog(Leveling(bot))
