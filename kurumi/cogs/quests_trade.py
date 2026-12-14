from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from kurumi.ui.embeds import error_embed, info_embed, success_embed
from kurumi.ui.views import SafeView

if TYPE_CHECKING:
    from kurumi.core.bot import KurumiBot


class QuestClaimView(SafeView):
    def __init__(self, bot: KurumiBot, user_id: int) -> None:
        super().__init__(timeout=120.0)
        self.bot = bot
        self.user_id = user_id

    @discord.ui.button(label="resgatar concluídas", style=discord.ButtonStyle.success)
    async def claim_btn(
        self, interaction: discord.Interaction, _btn: discord.ui.Button[QuestClaimView]
    ) -> None:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message(
                embed=error_embed("apenas o dono destas missões pode resgatar."), ephemeral=True
            )
            return
        await interaction.response.defer()
        summary = await self.bot.quest_service.claim_completed(self.user_id)
        if summary.claimed_count == 0:
            await interaction.followup.send(
                embed=info_embed("nenhuma missão concluída para resgatar ainda."), ephemeral=True
            )
            return
        self.claim_btn.disabled = True
        await interaction.edit_original_response(view=self)
        await interaction.followup.send(
            embed=success_embed(
                f"você resgatou `{summary.claimed_count}` missão(ões)!\n"
                f"recompensas · `+{summary.total_coins:,} moedas` · `+{summary.total_xp} xp`",
                title="missões resgatadas",
            )
        )


class TradeEscrowView(SafeView):
    """2-step mutual confirmation escrow view for safe atomic player-to-player trades."""

    def __init__(
        self,
        bot: KurumiBot,
        *,
        user_a: int,
        user_b: int,
        coins_a: int,
        item_a: str | None,
        qty_a: int,
        coins_b: int,
        item_b: str | None,
        qty_b: int,
    ) -> None:
        super().__init__(timeout=120.0)
        self.bot = bot
        self.user_a = user_a
        self.user_b = user_b
        self.coins_a = coins_a
        self.item_a = item_a
        self.qty_a = qty_a
        self.coins_b = coins_b
        self.item_b = item_b
        self.qty_b = qty_b
        self.confirmed_users: set[int] = set()

    @discord.ui.button(label="confirmar troca", style=discord.ButtonStyle.success)
    async def confirm_btn(
        self, interaction: discord.Interaction, _btn: discord.ui.Button[TradeEscrowView]
    ) -> None:
        if interaction.user.id not in (self.user_a, self.user_b):
            await interaction.response.send_message(
                embed=error_embed("você não faz parte desta troca."), ephemeral=True
            )
            return

        self.confirmed_users.add(interaction.user.id)
        if len(self.confirmed_users) < 2:
            await interaction.response.send_message(
                embed=info_embed(
                    f"{interaction.user.mention} confirmou a troca! aguardando a confirmação do outro membro."
                )
            )
            return

        await interaction.response.defer()
        await self.bot.activity_service.execute_trade(
            user_a=self.user_a,
            user_b=self.user_b,
            coins_a=self.coins_a,
            item_a=self.item_a,
            qty_a=self.qty_a,
            coins_b=self.coins_b,
            item_b=self.item_b,
            qty_b=self.qty_b,
        )
        self.stop()
        await interaction.edit_original_response(
            embed=success_embed(
                f"troca entre <@{self.user_a}> e <@{self.user_b}> concluída com sucesso!",
                title="troca finalizada",
            ),
            view=None,
        )

    @discord.ui.button(label="cancelar", style=discord.ButtonStyle.danger)
    async def cancel_btn(
        self, interaction: discord.Interaction, _btn: discord.ui.Button[TradeEscrowView]
    ) -> None:
        if interaction.user.id not in (self.user_a, self.user_b):
            await interaction.response.send_message(
                embed=error_embed("você não faz parte desta troca."), ephemeral=True
            )
            return
        self.stop()
        await interaction.response.edit_message(
            embed=info_embed(f"troca cancelada por {interaction.user.mention}.", title="troca cancelada"),
            view=None,
        )


class QuestsTrade(commands.Cog):
    """Daily/weekly quests (/missoes), safe 2-step trading (/trocar), and /loteria."""

    loteria = app_commands.Group(
        name="loteria",
        description="participa da loteria acumulada do servidor.",
        guild_only=True,
    )

    def __init__(self, bot: KurumiBot) -> None:
        self.bot = bot

    @app_commands.command(name="missoes", description="exibe suas missões diárias e semanais.")
    @app_commands.guild_only()
    async def missoes(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True)
        quests = await self.bot.quest_service.get_or_init_quests(interaction.user.id)
        lines: list[str] = []
        has_claimable = False
        for rec in quests:
            qdef = self.bot.catalogs.quests.get(rec.quest_id)
            if qdef is None:
                continue
            tag = "diária" if rec.period_type == "daily" else "semanal"
            status_icon = "✅" if rec.status == "claimed" else ("🎁" if rec.status == "completed" else "▫️")
            if rec.status == "completed":
                has_claimable = True
            lines.append(
                f"{status_icon} `[{tag}]` **{qdef.name}** — `{rec.progress}/{rec.target}`\n"
                f"  {qdef.description} (`+{qdef.reward_coins} moedas`, `+{qdef.reward_xp} xp`)"
            )

        view = QuestClaimView(self.bot, interaction.user.id) if has_claimable else None
        if view is not None:
            view.message = await interaction.followup.send(
                embed=info_embed("\n".join(lines), title="suas missões"),
                view=view,
                wait=True,
            )
        else:
            await interaction.followup.send(
                embed=info_embed("\n".join(lines), title="suas missões")
            )

    @app_commands.command(name="trocar", description="propõe uma troca segura de moedas e/ou itens com outro membro.")
    @app_commands.describe(
        membro="membro para trocar",
        suas_moedas="moedas que você oferece",
        seu_item="id do item que você oferece (opcional)",
        sua_qtd="quantidade do seu item (padrão: 1)",
        moedas_deles="moedas que você pede em troca",
        item_deles="id do item que você pede em troca (opcional)",
        qtd_deles="quantidade do item pedido (padrão: 1)",
    )
    @app_commands.guild_only()
    async def trocar(
        self,
        interaction: discord.Interaction,
        membro: discord.Member,
        suas_moedas: app_commands.Range[int, 0, 10_000_000] = 0,
        seu_item: str | None = None,
        sua_qtd: app_commands.Range[int, 1, 99] = 1,
        moedas_deles: app_commands.Range[int, 0, 10_000_000] = 0,
        item_deles: str | None = None,
        qtd_deles: app_commands.Range[int, 1, 99] = 1,
    ) -> None:
        if membro.bot or membro.id == interaction.user.id:
            await interaction.response.send_message(
                embed=error_embed("selecione outro membro válido para trocar."), ephemeral=True
            )
            return

        offer_a = []
        if suas_moedas > 0:
            offer_a.append(f"`{suas_moedas:,} moedas`")
        if seu_item:
            offer_a.append(f"`{sua_qtd}x {seu_item.lower()}`")

        offer_b = []
        if moedas_deles > 0:
            offer_b.append(f"`{moedas_deles:,} moedas`")
        if item_deles:
            offer_b.append(f"`{qtd_deles}x {item_deles.lower()}`")

        view = TradeEscrowView(
            self.bot,
            user_a=interaction.user.id,
            user_b=membro.id,
            coins_a=suas_moedas,
            item_a=seu_item.strip().lower() if seu_item else None,
            qty_a=sua_qtd if seu_item else 0,
            coins_b=moedas_deles,
            item_b=item_deles.strip().lower() if item_deles else None,
            qty_b=qtd_deles if item_deles else 0,
        )
        await interaction.response.send_message(
            content=membro.mention,
            embed=info_embed(
                f"{interaction.user.mention} oferece · {', '.join(offer_a) or 'nada'}\n"
                f"{membro.mention} oferece · {', '.join(offer_b) or 'nada'}\n\n"
                "ambos precisam clicar em **confirmar troca** para concluir.",
                title="proposta de troca",
            ),
            view=view,
        )
        view.message = await interaction.original_response()

    @loteria.command(name="ver", description="mostra o prêmio acumulado da rodada atual da loteria.")
    async def loteria_ver(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        await interaction.response.defer(thinking=True)
        rnd = await self.bot.activity_repo.get_open_lottery(interaction.guild.id)
        if rnd is None:
            await interaction.followup.send(
                embed=info_embed(
                    "nenhuma rodada aberta no momento. compre um bilhete com `/loteria comprar` para iniciar!",
                    title="🎟️ loteria do servidor",
                )
            )
            return
        tickets = await self.bot.activity_repo.get_lottery_tickets(rnd.id)
        total_t = sum(c for _, c in tickets)
        await interaction.followup.send(
            embed=info_embed(
                f"prêmio acumulado · **`{rnd.pot:,} moedas`**\n"
                f"preço do bilhete · `{rnd.ticket_price:,} moedas` · bilhetes vendidos · `{total_t}`\n"
                f"sorteio em · `{rnd.ends_at[:16].replace('T', ' ')} utc`",
                title=f"🎟️ loteria #{rnd.id}",
            )
        )

    @loteria.command(name="comprar", description="compra bilhetes para a loteria atual do servidor.")
    @app_commands.describe(bilhetes="quantidade de bilhetes (1 a 50)")
    async def loteria_comprar(
        self,
        interaction: discord.Interaction,
        bilhetes: app_commands.Range[int, 1, 50] = 1,
    ) -> None:
        assert interaction.guild is not None
        await interaction.response.defer(thinking=True)
        round_id, cost, new_pot = await self.bot.activity_service.buy_lottery_tickets(
            interaction.guild.id, interaction.user.id, bilhetes
        )
        await interaction.followup.send(
            embed=success_embed(
                f"você comprou `{bilhetes}` bilhete(s) por `{cost:,} moedas` na rodada `#{round_id}`!\n"
                f"prêmio acumulado atual · **`{new_pot:,} moedas`**",
                title="🎟️ bilhetes comprados",
            )
        )


async def setup(bot: KurumiBot) -> None:
    await bot.add_cog(QuestsTrade(bot))
