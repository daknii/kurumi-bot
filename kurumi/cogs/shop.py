from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from kurumi.ui.embeds import info_embed, success_embed

if TYPE_CHECKING:
    from kurumi.core.bot import KurumiBot


class Shop(commands.Cog):
    """Shop and inventory commands: /loja, /comprar, /inventario, /usar."""

    def __init__(self, bot: KurumiBot) -> None:
        self.bot = bot

    async def _shop_item_autocomplete(
        self,
        _interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        q = current.strip().lower()
        return [
            app_commands.Choice(name=f"{it.name} ({it.price:,} moedas)", value=it.item_id)
            for it in self.bot.shop_service.list_items()
            if q in it.item_id or q in it.name
        ][:25]

    @app_commands.command(name="loja", description="lista os itens disponíveis na loja da kurumi.")
    @app_commands.guild_only()
    async def loja(self, interaction: discord.Interaction) -> None:
        items = self.bot.shop_service.list_items()
        lines = [
            f"• **{it.name}** (`{it.item_id}`) — `{it.price:,} moedas`\n  {it.description}"
            for it in items
        ]
        await interaction.response.send_message(
            embed=info_embed(
                "\n".join(lines),
                title="loja da kurumi",
                footer="use /comprar <item> para adquirir",
            )
        )

    @app_commands.command(name="comprar", description="compra um item da loja usando moedas da carteira.")
    @app_commands.describe(item="item da loja", quantidade="quantidade (1 a 99)")
    @app_commands.autocomplete(item=_shop_item_autocomplete)
    @app_commands.guild_only()
    async def comprar(
        self,
        interaction: discord.Interaction,
        item: str,
        quantidade: app_commands.Range[int, 1, 99] = 1,
    ) -> None:
        await interaction.response.defer(thinking=True)
        res = await self.bot.shop_service.buy_item(interaction.user.id, item, quantidade)
        await interaction.followup.send(
            embed=success_embed(
                f"você comprou `{res.quantity}x` **{res.item.name}** por `{res.total_cost:,} moedas`.\n"
                f"carteira atual · `{res.new_balance:,} moedas`",
                title="compra realizada",
            )
        )

    @app_commands.command(name="inventario", description="exibe os itens no inventário de um membro.")
    @app_commands.describe(membro="membro para consultar o inventário (opcional)")
    @app_commands.guild_only()
    async def inventario(
        self,
        interaction: discord.Interaction,
        membro: discord.Member | None = None,
    ) -> None:
        await interaction.response.defer(thinking=True)
        target = membro or interaction.user
        rows = await self.bot.economy_repo.get_inventory(target.id)
        if not rows:
            await interaction.followup.send(
                embed=info_embed(
                    "o inventário está vazio. visite a `/loja`!",
                    title=f"inventário · {target.display_name.lower()}",
                ),
            )
            return

        lines: list[str] = []
        for row in rows:
            meta = self.bot.shop_service.get_item(row.item_id)
            label = meta.name if meta else row.item_id
            lines.append(f"• **{label}** (`{row.item_id}`) — `x{row.quantity}`")

        await interaction.followup.send(
            embed=info_embed(
                "\n".join(lines),
                title=f"inventário · {target.display_name.lower()}",
                footer="use /usar <item> para itens consumíveis",
            )
        )

    @app_commands.command(name="usar", description="usa um item consumível do seu inventário.")
    @app_commands.describe(item="item do inventário para usar")
    @app_commands.autocomplete(item=_shop_item_autocomplete)
    @app_commands.guild_only()
    async def usar(self, interaction: discord.Interaction, item: str) -> None:
        await interaction.response.defer(thinking=True)
        res = await self.bot.shop_service.use_item(interaction.user.id, item)
        await interaction.followup.send(
            embed=success_embed(res.message, title=f"item usado · {res.item.name}")
        )


async def setup(bot: KurumiBot) -> None:
    await bot.add_cog(Shop(bot))
