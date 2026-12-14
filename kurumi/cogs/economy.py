from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from kurumi.ui.embeds import error_embed, info_embed, success_embed

if TYPE_CHECKING:
    from kurumi.core.bot import KurumiBot


class Economy(commands.Cog):
    """Simple V1 coins economy commands: /saldo, /daily, /depositar, /sacar, /pagar."""

    def __init__(self, bot: KurumiBot) -> None:
        self.bot = bot

    @app_commands.command(name="saldo", description="exibe o saldo de moedas na carteira e no banco.")
    @app_commands.describe(membro="membro para consultar o saldo (opcional)")
    @app_commands.guild_only()
    async def saldo(
        self,
        interaction: discord.Interaction,
        membro: discord.Member | None = None,
    ) -> None:
        await interaction.response.defer(thinking=True)
        target = membro or interaction.user
        w = await self.bot.economy_service.get_wallet(target.id)
        embed = info_embed(
            "\n".join(
                [
                    f"carteira · `{w.wallet_balance:,} moedas`",
                    f"banco · `{w.bank_balance:,} / {w.bank_capacity:,} moedas`",
                    f"patrimônio total · `{w.net_worth:,} moedas`",
                ]
            ),
            title=f"saldo · {target.display_name.lower()}",
        )
        embed.set_thumbnail(url=target.display_avatar.url)
        await interaction.followup.send(embed=embed)

    @app_commands.command(name="daily", description="resgata sua recompensa diária de moedas.")
    @app_commands.guild_only()
    async def daily(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True)
        res = await self.bot.economy_service.claim_daily(interaction.user.id)
        await interaction.followup.send(
            embed=success_embed(
                "\n".join(
                    [
                        f"recompensa · `+{res.coins_awarded:,} moedas`",
                        f"sequência atual · `{res.streak} dia(s)` (recorde: `{res.best_streak}`)",
                        f"carteira atual · `{res.new_balance:,} moedas`",
                    ]
                ),
                title="recompensa diária resgatada",
            )
        )

    @app_commands.command(name="depositar", description="guarda moedas da carteira no banco.")
    @app_commands.describe(quantia="quantidade de moedas para depositar")
    @app_commands.guild_only()
    async def depositar(
        self,
        interaction: discord.Interaction,
        quantia: app_commands.Range[int, 1, 10_000_000],
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        w = await self.bot.economy_service.deposit(interaction.user.id, quantia)
        await interaction.followup.send(
            embed=success_embed(
                f"você depositou `{quantia:,} moedas`.\n"
                f"carteira · `{w.wallet_balance:,}` · banco · `{w.bank_balance:,}/{w.bank_capacity:,}`",
                title="depósito realizado",
            ),
            ephemeral=True,
        )

    @app_commands.command(name="sacar", description="retira moedas do banco para a carteira.")
    @app_commands.describe(quantia="quantidade de moedas para sacar")
    @app_commands.guild_only()
    async def sacar(
        self,
        interaction: discord.Interaction,
        quantia: app_commands.Range[int, 1, 10_000_000],
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        w = await self.bot.economy_service.withdraw(interaction.user.id, quantia)
        await interaction.followup.send(
            embed=success_embed(
                f"você sacou `{quantia:,} moedas`.\n"
                f"carteira · `{w.wallet_balance:,}` · banco · `{w.bank_balance:,}/{w.bank_capacity:,}`",
                title="saque realizado",
            ),
            ephemeral=True,
        )

    @app_commands.command(name="pagar", description="transfere moedas da sua carteira para outro membro.")
    @app_commands.describe(
        membro="membro que receberá as moedas",
        quantia="quantidade de moedas para transferir",
    )
    @app_commands.guild_only()
    async def pagar(
        self,
        interaction: discord.Interaction,
        membro: discord.Member,
        quantia: app_commands.Range[int, 1, 10_000_000],
    ) -> None:
        if membro.bot:
            await interaction.response.send_message(
                embed=error_embed("não é possível transferir moedas para bots."),
                ephemeral=True,
            )
            return

        await interaction.response.defer(thinking=True)
        res = await self.bot.economy_service.pay(interaction.user.id, membro.id, quantia)
        await interaction.followup.send(
            embed=success_embed(
                f"{interaction.user.mention} transferiu `{res.amount:,} moedas` para {membro.mention}.\n"
                f"seu saldo atual · `{res.sender_balance:,} moedas`",
                title="transferência concluída",
            )
        )


async def setup(bot: KurumiBot) -> None:
    await bot.add_cog(Economy(bot))
