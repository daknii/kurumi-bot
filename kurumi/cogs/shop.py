from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from kurumi.data.loader import ItemDef
from kurumi.ui.cards import ShopCardData, ShopHighlight, render_shop_card
from kurumi.ui.embeds import info_embed, success_embed

if TYPE_CHECKING:
    from kurumi.core.bot import KurumiBot

SHOP_CARD_FILENAME = "kurumi-loja.png"
_PET_ITEM_IDS = frozenset({"ovo_basico", "ovo_mistico", "incubadora", "petisco_pet", "estrela_ascensao"})


def _build_shop_highlights(items: list[ItemDef]) -> list[ShopHighlight]:
    groups: dict[str, list[ItemDef]] = {
        "ferramentas": [],
        "ovos & pets": [],
        "consumíveis": [],
    }
    for it in items:
        if it.category == "tool":
            groups["ferramentas"].append(it)
        elif it.item_id in _PET_ITEM_IDS or "ovo" in it.item_id or "pet" in it.item_id:
            groups["ovos & pets"].append(it)
        else:
            groups["consumíveis"].append(it)

    highlights: list[ShopHighlight] = []
    for label, group_items in groups.items():
        if not group_items:
            continue
        min_price = min(i.price for i in group_items)
        sample = ", ".join(i.name for i in group_items[:3])
        highlights.append(
            ShopHighlight(
                category=label,
                count=len(group_items),
                min_price=min_price,
                sample=sample,
            )
        )
    return highlights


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
        await interaction.response.defer(thinking=True)
        items = self.bot.shop_service.list_items()
        lines = [
            f"• **{it.name}** (`{it.item_id}`) — `{it.price:,} moedas`\n  {it.description}"
            for it in items
        ]
        card_data = ShopCardData(
            total_items=len(items),
            highlights=_build_shop_highlights(items),
        )
        buf = await asyncio.to_thread(render_shop_card, card_data)
        card_file = discord.File(fp=buf, filename=SHOP_CARD_FILENAME)
        embed = info_embed(
            "\n".join(lines),
            title="loja da kurumi",
            footer="use /comprar <item> para adquirir",
        )
        embed.set_image(url=f"attachment://{SHOP_CARD_FILENAME}")
        await interaction.followup.send(embed=embed, file=card_file)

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
