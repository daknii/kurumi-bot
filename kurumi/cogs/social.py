from __future__ import annotations

import re
from typing import TYPE_CHECKING, cast

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from kurumi.ui.embeds import error_embed, info_embed, success_embed
from kurumi.ui.media import create_safe_http_session
from kurumi.ui.views import SafeView, handle_interaction_error

if TYPE_CHECKING:
    from kurumi.core.bot import KurumiBot


class ReturnInteractionView(SafeView):
    """Interactive button allowing the target to return a roleplay action."""

    def __init__(
        self,
        bot: KurumiBot,
        *,
        session: aiohttp.ClientSession,
        actor_id: int,
        target_id: int,
        action_type: str,
        return_label: str,
    ) -> None:
        super().__init__(timeout=180.0)
        self.bot = bot
        self.session = session
        self.actor_id = actor_id
        self.target_id = target_id
        self.action_type = action_type
        self.return_btn.label = return_label

    @discord.ui.button(label="retribuir", style=discord.ButtonStyle.secondary)
    async def return_btn(
        self,
        interaction: discord.Interaction,
        _button: discord.ui.Button[ReturnInteractionView],
    ) -> None:
        if interaction.user.id != self.target_id:
            await interaction.response.send_message(
                embed=error_embed("apenas quem recebeu a ação pode retribuir."),
                ephemeral=True,
            )
            return

        await interaction.response.defer()
        res = await self.bot.social_service.perform_interaction(
            actor_id=self.target_id,
            target_id=self.actor_id,
            action_type=self.action_type,
            channel_id=interaction.channel_id or 0,
            http_session=self.session,
        )
        text = res.template.format(actor=f"<@{self.target_id}>", target=f"<@{self.actor_id}>")
        count_val = res.pair_count if self.action_type == "kiss" else res.target_received
        footer = f"{count_val} {res.counter_label}" + (
            f" · anime: {res.anime_name.lower()}" if res.anime_name else ""
        )
        embed = info_embed(text, footer=footer)
        if res.gif_url:
            embed.set_image(url=res.gif_url)

        self.return_btn.disabled = True
        await interaction.edit_original_response(view=self)
        await interaction.followup.send(embed=embed)


class MarriageProposalButton(
    discord.ui.DynamicItem[discord.ui.Button[discord.ui.View]],
    template=r"kurumi:marry:(?P<proposer_id>[0-9]+):(?P<target_id>[0-9]+):(?P<action>accept|decline)",
):
    """Persistent accept/decline button for marriage proposals across bot restarts."""

    def __init__(self, proposer_id: int, target_id: int, action: str) -> None:
        label = "aceitar" if action == "accept" else "recusar"
        style = (
            discord.ButtonStyle.success
            if action == "accept"
            else discord.ButtonStyle.danger
        )
        super().__init__(
            discord.ui.Button(
                label=label,
                style=style,
                custom_id=f"kurumi:marry:{proposer_id}:{target_id}:{action}",
            )
        )
        self.proposer_id = proposer_id
        self.target_id = target_id
        self.action = action

    @classmethod
    async def from_custom_id(
        cls,
        _interaction: discord.Interaction,
        _item: discord.ui.Item[discord.ui.View],
        match: re.Match[str],
    ) -> MarriageProposalButton:
        return cls(
            int(match.group("proposer_id")),
            int(match.group("target_id")),
            match.group("action"),
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        try:
            if interaction.user.id != self.target_id:
                await interaction.response.send_message(
                    embed=error_embed("apenas quem recebeu o pedido pode responder."),
                    ephemeral=True,
                )
                return

            bot = cast("KurumiBot", interaction.client)
            await interaction.response.defer()
            if self.action == "accept":
                await bot.social_service.accept_marriage(self.proposer_id, self.target_id)
                embed = success_embed(
                    f"<@{self.proposer_id}> e <@{self.target_id}> agora estão casados!\n"
                    "uma **árvore do amor** foi plantada — use `/arvore` para cuidar dela juntos.",
                    title="disseram sim!",
                )
            else:
                await bot.social_service.decline_marriage(self.proposer_id, self.target_id)
                embed = info_embed(
                    f"<@{self.target_id}> recusou o pedido de casamento de <@{self.proposer_id}>.",
                    title="pedido recusado",
                )
            await interaction.edit_original_response(embed=embed, view=None)
        except Exception as exc:
            await handle_interaction_error(
                interaction,
                exc,
                f"DynamicItem MarriageProposalButton(proposer={self.proposer_id}, target={self.target_id}, action={self.action})",
            )


class MarriageProposalView(SafeView):
    """Accept / Decline buttons for a marriage proposal."""

    def __init__(self, bot: KurumiBot, *, proposer_id: int, target_id: int) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        self.proposer_id = proposer_id
        self.target_id = target_id
        self.add_item(MarriageProposalButton(proposer_id, target_id, "accept"))
        self.add_item(MarriageProposalButton(proposer_id, target_id, "decline"))


class LoveTreeView(SafeView):
    """Interactive watering button for a couple's Love Tree."""

    def __init__(self, bot: KurumiBot, *, user_a: int, user_b: int) -> None:
        super().__init__(timeout=180.0)
        self.bot = bot
        self.user_a = user_a
        self.user_b = user_b

    @discord.ui.button(label="regar árvore", style=discord.ButtonStyle.success)
    async def water_btn(
        self,
        interaction: discord.Interaction,
        _button: discord.ui.Button[LoveTreeView],
    ) -> None:
        if interaction.user.id not in (self.user_a, self.user_b):
            await interaction.response.send_message(
                embed=error_embed("apenas o casal pode regar esta árvore."),
                ephemeral=True,
            )
            return
        await interaction.response.defer(thinking=True)
        res = await self.bot.social_service.water_love_tree(interaction.user.id)
        note = "ambos regaram hoje! (+50 xp)" if res.both_watered_today else "falta seu par regar hoje (+25 xp)."
        lvl_note = f"\n✨ a árvore subiu para o **nível {res.tree.level}**!" if res.leveled_up else ""
        await interaction.followup.send(
            embed=success_embed(
                f"{interaction.user.mention} regou **{res.tree.name}**!\n"
                f"nível · `{res.tree.level}` · xp · `{res.tree.xp}/100`\n{note}{lvl_note}",
                title="árvore regada",
            )
        )


class Social(commands.Cog):
    """Roleplay GIF interactions, charisma (/rep), marriages, love tree, /ship, and blocklist."""

    def __init__(self, bot: KurumiBot) -> None:
        self.bot = bot
        self._http_session: aiohttp.ClientSession | None = None

    async def cog_load(self) -> None:
        self._http_session = create_safe_http_session()

    async def cog_unload(self) -> None:
        if self._http_session is not None and not self._http_session.closed:
            await self._http_session.close()
            self._http_session = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._http_session is None or self._http_session.closed:
            self._http_session = create_safe_http_session()
        return self._http_session

    @app_commands.command(name="interact", description="interage com outro membro usando gifs de anime.")
    @app_commands.describe(acao="tipo de interação", membro="membro alvo")
    @app_commands.choices(
        acao=[
            app_commands.Choice(name="abraçar (hug)", value="hug"),
            app_commands.Choice(name="cafuné (pat)", value="pat"),
            app_commands.Choice(name="beijar (kiss)", value="kiss"),
            app_commands.Choice(name="tapa (slap)", value="slap"),
            app_commands.Choice(name="cutucar (poke)", value="poke"),
            app_commands.Choice(name="aconchegar (cuddle)", value="cuddle"),
            app_commands.Choice(name="acenar (wave)", value="wave"),
            app_commands.Choice(name="toca aqui (highfive)", value="highfive"),
            app_commands.Choice(name="atirar (bang)", value="bang"),
            app_commands.Choice(name="morder (bite)", value="bite"),
            app_commands.Choice(name="tchau (bye)", value="bye"),
            app_commands.Choice(name="beliscar bochechas (cheeks)", value="cheeks"),
            app_commands.Choice(name="alimentar (feed)", value="feed"),
            app_commands.Choice(name="dar as mãos (handhold)", value="handhold"),
            app_commands.Choice(name="oi (hi)", value="hi"),
            app_commands.Choice(name="chutar (kick)", value="kick"),
            app_commands.Choice(name="nocautear (knockout)", value="knockout"),
            app_commands.Choice(name="lamber (lick)", value="lick"),
            app_commands.Choice(name="socar (punch)", value="punch"),
        ]
    )
    @app_commands.guild_only()
    async def interact(
        self,
        interaction: discord.Interaction,
        acao: app_commands.Choice[str],
        membro: discord.Member,
    ) -> None:
        if membro.bot:
            await interaction.response.send_message(
                embed=error_embed("não é possível usar interações com bots."),
                ephemeral=True,
            )
            return

        await interaction.response.defer()
        session = await self._get_session()
        res = await self.bot.social_service.perform_interaction(
            actor_id=interaction.user.id,
            target_id=membro.id,
            action_type=acao.value,
            channel_id=interaction.channel_id or 0,
            http_session=session,
        )
        text = res.template.format(actor=interaction.user.mention, target=membro.mention)
        count_val = res.pair_count if acao.value == "kiss" else res.target_received
        footer = f"{count_val} {res.counter_label}" + (
            f" · anime: {res.anime_name.lower()}" if res.anime_name else ""
        )
        embed = info_embed(text, footer=footer)
        if res.gif_url:
            embed.set_image(url=res.gif_url)

        view = ReturnInteractionView(
            self.bot,
            session=session,
            actor_id=interaction.user.id,
            target_id=membro.id,
            action_type=acao.value,
            return_label=res.return_label,
        )
        view.message = await interaction.followup.send(embed=embed, view=view, wait=True)

    @app_commands.command(name="act", description="expressa uma ação ou emoção individual com gif de anime.")
    @app_commands.describe(acao="ação ou emoção")
    @app_commands.choices(
        acao=[
            app_commands.Choice(name="dançar (dance)", value="dance"),
            app_commands.Choice(name="dormir (sleep)", value="sleep"),
            app_commands.Choice(name="chorar (cry)", value="cry"),
            app_commands.Choice(name="rir (laugh)", value="laugh"),
            app_commands.Choice(name="corar (blush)", value="blush"),
            app_commands.Choice(name="convencido (smug)", value="smug"),
        ]
    )
    @app_commands.guild_only()
    async def act(self, interaction: discord.Interaction, acao: app_commands.Choice[str]) -> None:
        meta = self.bot.social_service.act_actions().get(acao.value)
        if meta is None:
            await interaction.response.send_message(
                embed=error_embed("ação inválida."), ephemeral=True
            )
            return

        await interaction.response.defer()
        session = await self._get_session()
        gif_url, anime_name = await self.bot.social_service.fetch_anime_gif(
            session, meta["api_endpoint"], channel_id=interaction.channel_id or 0
        )
        embed = info_embed(
            meta["template"].format(actor=interaction.user.mention),
            footer=f"anime: {anime_name.lower()}" if anime_name else None,
        )
        if gif_url:
            embed.set_image(url=gif_url)
        await interaction.followup.send(embed=embed)

    @app_commands.command(name="rep", description="dá um ponto de carisma/reputação para outro membro.")
    @app_commands.describe(membro="membro que receberá o ponto de carisma")
    @app_commands.guild_only()
    async def rep(self, interaction: discord.Interaction, membro: discord.Member) -> None:
        if membro.bot:
            await interaction.response.send_message(
                embed=error_embed("não é possível dar carisma para bots."), ephemeral=True
            )
            return
        await interaction.response.defer(thinking=True)
        res = await self.bot.social_service.give_charisma(interaction.user.id, membro.id)
        await interaction.followup.send(
            embed=success_embed(
                f"{interaction.user.mention} deu `+1` ponto de carisma para {membro.mention}!\n"
                f"total de carisma · `{res.new_points}`",
                title="carisma entregue",
            )
        )

    @app_commands.command(name="casar", description="propõe casamento a outro membro do servidor.")
    @app_commands.describe(membro="membro para pedir em casamento")
    @app_commands.guild_only()
    async def casar(self, interaction: discord.Interaction, membro: discord.Member) -> None:
        if membro.bot:
            await interaction.response.send_message(
                embed=error_embed("não é possível se casar com bots."), ephemeral=True
            )
            return
        await interaction.response.defer()
        await self.bot.social_service.propose_marriage(interaction.user.id, membro.id)
        view = MarriageProposalView(self.bot, proposer_id=interaction.user.id, target_id=membro.id)
        try:
            await interaction.followup.send(
                content=membro.mention,
                embed=info_embed(
                    f"{interaction.user.mention} pediu {membro.mention} em casamento!\n"
                    "clique abaixo para aceitar ou recusar.",
                    title="pedido de casamento",
                ),
                view=view,
            )
        except Exception:
            await self.bot.social_service.expire_marriage_proposal(
                interaction.user.id, membro.id
            )
            raise

    @app_commands.command(name="cancelar-casar", description="cancela um pedido de casamento pendente.")
    @app_commands.describe(membro="membro do pedido pendente")
    @app_commands.guild_only()
    async def cancelar_casar(self, interaction: discord.Interaction, membro: discord.Member) -> None:
        await interaction.response.defer(thinking=True)
        await self.bot.social_service.cancel_marriage_proposal(interaction.user.id, membro.id)
        await interaction.followup.send(
            embed=info_embed(
                f"o pedido de casamento entre {interaction.user.mention} e {membro.mention} foi cancelado.",
                title="pedido cancelado",
            )
        )

    @app_commands.command(name="divorciar", description="encerra um casamento ativo com outro membro.")
    @app_commands.describe(membro="parceiro(a) atual")
    @app_commands.guild_only()
    async def divorciar(self, interaction: discord.Interaction, membro: discord.Member) -> None:
        await interaction.response.defer(thinking=True)
        await self.bot.social_service.divorce(interaction.user.id, membro.id)
        await interaction.followup.send(
            embed=info_embed(
                f"{interaction.user.mention} e {membro.mention} se divorciaram.",
                title="divórcio registrado",
            )
        )

    @app_commands.command(name="arvore", description="visualiza e rega a árvore do amor com seu par.")
    @app_commands.guild_only()
    async def arvore(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True)
        marriage = await self.bot.social_repo.get_active_marriage_for_user(interaction.user.id)
        if marriage is None:
            await interaction.followup.send(
                embed=info_embed("você ainda não está casado(a). use `/casar` para começar!", title="árvore do amor"),
            )
            return

        tree = await self.bot.social_repo.get_love_tree(marriage.id)
        if tree is None:
            await interaction.followup.send(
                embed=error_embed("árvore não encontrada."),
            )
            return

        embed = info_embed(
            "\n".join(
                [
                    f"casal · <@{marriage.user_a}> & <@{marriage.user_b}>",
                    f"nível · `{tree.level}/30` · xp · `{tree.xp}/100`",
                    f"última rega · <@{marriage.user_a}>: `{tree.last_watered_a or 'nunca'}` · <@{marriage.user_b}>: `{tree.last_watered_b or 'nunca'}`",
                ]
            ),
            title=f"🌱 {tree.name}",
            footer="reguem todos os dias para evoluir juntos",
        )
        view = LoveTreeView(self.bot, user_a=marriage.user_a, user_b=marriage.user_b)
        view.message = await interaction.followup.send(embed=embed, view=view, wait=True)

    @app_commands.command(name="ship", description="calcula a compatibilidade entre dois membros.")
    @app_commands.describe(membro1="primeiro membro", membro2="segundo membro (opcional)")
    @app_commands.guild_only()
    async def ship(
        self,
        interaction: discord.Interaction,
        membro1: discord.Member,
        membro2: discord.Member | None = None,
    ) -> None:
        second = membro2 or interaction.user
        res = self.bot.social_service.compute_ship(
            membro1.id, second.id, membro1.display_name, second.display_name
        )
        filled = round((res.percent / 100) * 10)
        bar = "█" * filled + "░" * (10 - filled)
        await interaction.response.send_message(
            embed=info_embed(
                "\n".join(
                    [
                        f"{membro1.mention} + {second.mention} = **{res.ship_name}**",
                        f"compatibilidade · `{bar}` **{res.percent}%**",
                        res.verdict,
                    ]
                ),
                title="medidor de compatibilidade",
            )
        )

    @app_commands.command(name="bloquear", description="bloqueia um membro de interagir com você na kurumi.")
    @app_commands.describe(membro="membro a bloquear")
    @app_commands.guild_only()
    async def bloquear(self, interaction: discord.Interaction, membro: discord.Member) -> None:
        if membro.id == interaction.user.id:
            await interaction.response.send_message(
                embed=error_embed("você não pode bloquear a si mesmo."), ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        added = await self.bot.social_repo.add_block(interaction.user.id, membro.id)
        msg = (
            f"{membro.mention} foi bloqueado(a) das suas interações sociais."
            if added
            else f"{membro.mention} já estava bloqueado(a)."
        )
        await interaction.followup.send(embed=info_embed(msg), ephemeral=True)

    @app_commands.command(name="desbloquear", description="remove um membro da sua lista de bloqueio social.")
    @app_commands.describe(membro="membro a desbloquear")
    @app_commands.guild_only()
    async def desbloquear(self, interaction: discord.Interaction, membro: discord.Member) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        removed = await self.bot.social_repo.remove_block(interaction.user.id, membro.id)
        msg = (
            f"{membro.mention} foi desbloqueado(a)."
            if removed
            else f"{membro.mention} não estava bloqueado(a)."
        )
        await interaction.followup.send(embed=info_embed(msg), ephemeral=True)


async def setup(bot: KurumiBot) -> None:
    await bot.add_cog(Social(bot))
