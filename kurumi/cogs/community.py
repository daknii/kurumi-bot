from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from kurumi.core.permissions import is_staff_member
from kurumi.ui.embeds import error_embed, info_embed, success_embed
from kurumi.ui.views import SafeView

if TYPE_CHECKING:
    from kurumi.core.bot import KurumiBot

STARBOARD_THRESHOLD = 3


def _star_emoji(count: int) -> str:
    if count >= 15:
        return "🌌"
    if count >= 10:
        return "💫"
    if count >= 6:
        return "✨"
    if count >= 4:
        return "🌟"
    return "⭐"


class GiveawayJoinView(SafeView):
    def __init__(self, bot: KurumiBot, giveaway_id: int) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        self.giveaway_id = giveaway_id

    @discord.ui.button(label="participar / sair", style=discord.ButtonStyle.primary, emoji="🎉")
    async def join_btn(
        self,
        interaction: discord.Interaction,
        _button: discord.ui.Button[GiveawayJoinView],
    ) -> None:
        await interaction.response.defer(ephemeral=True)
        gw = await self.bot.community_repo.get_giveaway(self.giveaway_id)
        if gw is None or gw.status != "active":
            await interaction.followup.send(
                embed=error_embed("este sorteio já foi encerrado."), ephemeral=True
            )
            return

        joined, total = await self.bot.community_repo.toggle_giveaway_entry(
            self.giveaway_id, interaction.user.id
        )
        status_msg = (
            f"você entrou no sorteio **#{self.giveaway_id}**! participantes: `{total}`."
            if joined
            else f"você saiu do sorteio **#{self.giveaway_id}**. participantes: `{total}`."
        )
        await interaction.followup.send(embed=info_embed(status_msg), ephemeral=True)


class SuggestionVoteView(SafeView):
    def __init__(self, bot: KurumiBot, suggestion_id: int) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        self.suggestion_id = suggestion_id

    async def _refresh_embed(
        self, interaction: discord.Interaction, ups: int, downs: int
    ) -> None:
        sug = await self.bot.community_repo.get_suggestion(self.suggestion_id)
        if sug is None:
            return
        embed = info_embed(
            f"{sug.content}\n\n"
            f"status · `{sug.status}` · votos · 👍 `{ups}` · 👎 `{downs}`",
            title=f"sugestão #{sug.id}",
            footer=f"autor id · {sug.author_id}",
        )
        await interaction.edit_original_response(embed=embed, view=self)

    @discord.ui.button(label="aprovar ideia", style=discord.ButtonStyle.success, emoji="👍")
    async def upvote(
        self, interaction: discord.Interaction, _btn: discord.ui.Button[SuggestionVoteView]
    ) -> None:
        await interaction.response.defer()
        ups, downs = await self.bot.community_repo.vote_suggestion(
            self.suggestion_id, interaction.user.id, 1
        )
        await self._refresh_embed(interaction, ups, downs)

    @discord.ui.button(label="contra", style=discord.ButtonStyle.secondary, emoji="👎")
    async def downvote(
        self, interaction: discord.Interaction, _btn: discord.ui.Button[SuggestionVoteView]
    ) -> None:
        await interaction.response.defer()
        ups, downs = await self.bot.community_repo.vote_suggestion(
            self.suggestion_id, interaction.user.id, -1
        )
        await self._refresh_embed(interaction, ups, downs)

    @discord.ui.button(label="aceitar (staff)", style=discord.ButtonStyle.primary)
    async def staff_approve(
        self, interaction: discord.Interaction, _btn: discord.ui.Button[SuggestionVoteView]
    ) -> None:
        await interaction.response.defer()
        if not await is_staff_member(self.bot.guild_repo, interaction.guild, interaction.user):
            await interaction.followup.send(
                embed=error_embed("apenas a staff pode aprovar sugestões."), ephemeral=True
            )
            return
        await self.bot.community_repo.update_suggestion_status(self.suggestion_id, "approved")
        sug = await self.bot.community_repo.get_suggestion(self.suggestion_id)
        if sug:
            await interaction.edit_original_response(
                embed=success_embed(
                    f"{sug.content}\n\nstatus · `aprovada por {interaction.user.display_name.lower()}`",
                    title=f"sugestão #{sug.id}",
                ),
                view=None,
            )

    @discord.ui.button(label="recusar (staff)", style=discord.ButtonStyle.danger)
    async def staff_reject(
        self, interaction: discord.Interaction, _btn: discord.ui.Button[SuggestionVoteView]
    ) -> None:
        await interaction.response.defer()
        if not await is_staff_member(self.bot.guild_repo, interaction.guild, interaction.user):
            await interaction.followup.send(
                embed=error_embed("apenas a staff pode recusar sugestões."), ephemeral=True
            )
            return
        await self.bot.community_repo.update_suggestion_status(self.suggestion_id, "rejected")
        sug = await self.bot.community_repo.get_suggestion(self.suggestion_id)
        if sug:
            await interaction.edit_original_response(
                embed=error_embed(
                    f"{sug.content}\n\nstatus · `recusada por {interaction.user.display_name.lower()}`",
                    title=f"sugestão #{sug.id}",
                ),
                view=None,
            )


class PollVoteButton(discord.ui.Button["PollVoteView"]):
    def __init__(self, idx: int, label: str) -> None:
        super().__init__(label=f"{idx + 1}. {label[:60]}", style=discord.ButtonStyle.secondary)
        self.option_idx = idx

    async def callback(self, interaction: discord.Interaction) -> None:
        assert self.view is not None
        view = self.view
        await interaction.response.defer()
        poll = await view.bot.community_repo.get_poll(view.poll_id)
        if poll is None or poll.status != "active":
            await interaction.followup.send(
                embed=error_embed("esta enquete já foi encerrada."), ephemeral=True
            )
            return

        tally = await view.bot.community_repo.vote_poll(
            view.poll_id,
            interaction.user.id,
            self.option_idx,
            multi_select=poll.multi_select,
        )
        total = sum(tally.values())
        lines = [
            f"`{i + 1}.` {opt} — `{tally.get(i, 0)} voto(s)`"
            for i, opt in enumerate(poll.options)
        ]
        await interaction.edit_original_response(
            embed=info_embed(
                "\n".join(lines),
                title=f"enquete #{poll.id} · {poll.question.lower()}",
                footer=f"total de votos · {total}",
            ),
            view=view,
        )


class PollVoteView(SafeView):
    def __init__(self, bot: KurumiBot, poll_id: int, options: list[str]) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        self.poll_id = poll_id
        for idx, opt in enumerate(options[:5]):
            self.add_item(PollVoteButton(idx, opt.lower()))


class Community(commands.Cog):
    """Welcome/farewell (opt-in per ADR-0001), Starboard, Birthdays, Giveaways, Suggestions, and Polls."""

    aniversario = app_commands.Group(
        name="aniversario",
        description="comandos de aniversário da comunidade.",
        guild_only=True,
    )
    sorteio = app_commands.Group(
        name="sorteio",
        description="gerencia sorteios na comunidade.",
        guild_only=True,
    )
    enquete = app_commands.Group(
        name="enquete",
        description="cria enquetes interativas com botões.",
        guild_only=True,
    )

    def __init__(self, bot: KurumiBot) -> None:
        self.bot = bot

    # --- Opt-in Welcome & Farewell (OFF by default so Kira never double-posts) ---
    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if member.bot:
            return
        cfg = await self.bot.guild_repo.get(member.guild.id)
        if not cfg.feature_welcome_enabled or not cfg.welcome_channel_id:
            return
        ch = member.guild.get_channel(cfg.welcome_channel_id)
        if not isinstance(ch, discord.TextChannel):
            return
        embed = info_embed(
            f"olá {member.mention}, bem-vindo(a) a **{member.guild.name.lower()}**!\n"
            f"agora somos `{member.guild.member_count or len(member.guild.members)}` membros.",
            title="bem-vindo(a)",
            footer=member.guild.name.lower(),
        )
        embed.set_thumbnail(url=member.display_avatar.url)
        with contextlib.suppress(discord.Forbidden, discord.HTTPException):
            await ch.send(embed=embed)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        if member.bot:
            return
        cfg = await self.bot.guild_repo.get(member.guild.id)
        if not cfg.feature_farewell_enabled or not cfg.farewell_channel_id:
            return
        ch = member.guild.get_channel(cfg.farewell_channel_id)
        if not isinstance(ch, discord.TextChannel):
            return
        embed = info_embed(
            f"**{member.display_name.lower()}** saiu do servidor.",
            footer=member.guild.name.lower(),
        )
        with contextlib.suppress(discord.Forbidden, discord.HTTPException):
            await ch.send(embed=embed)

    # --- Starboard ---
    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent) -> None:
        if payload.guild_id is None or str(payload.emoji) != "⭐":
            return
        guild = self.bot.get_guild(payload.guild_id)
        if guild is None:
            return
        cfg = await self.bot.guild_repo.get(guild.id)
        if not cfg.starboard_channel_id or payload.channel_id == cfg.starboard_channel_id:
            return

        star_channel = guild.get_channel(cfg.starboard_channel_id)
        src_channel = guild.get_channel(payload.channel_id)
        if not isinstance(star_channel, discord.TextChannel) or not isinstance(
            src_channel, discord.TextChannel
        ):
            return

        try:
            msg = await src_channel.fetch_message(payload.message_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return

        if msg.author.bot:
            return

        star_count = 0
        for reaction in msg.reactions:
            if str(reaction.emoji) == "⭐":
                star_count = reaction.count
                break

        if star_count < STARBOARD_THRESHOLD:
            return

        existing = await self.bot.community_repo.get_starboard_entry(msg.id)
        content_preview = msg.content[:1500] if msg.content else "*[anexo/mídia]*"
        embed = info_embed(
            f"{content_preview}\n\n[ir para a mensagem original]({msg.jump_url})",
            title=f"{_star_emoji(star_count)} {star_count} · #{src_channel.name.lower()}",
            footer=f"por {msg.author.display_name.lower()}",
        )
        embed.set_thumbnail(url=msg.author.display_avatar.url)
        if msg.attachments:
            first_att = msg.attachments[0]
            if first_att.content_type and first_att.content_type.startswith("image/"):
                embed.set_image(url=first_att.url)

        if existing is not None:
            try:
                star_msg = await star_channel.fetch_message(existing.starboard_message_id)
                await star_msg.edit(embed=embed)
                await self.bot.community_service.record_starboard_highlight(
                    source_message_id=msg.id,
                    guild_id=guild.id,
                    source_channel_id=src_channel.id,
                    author_id=msg.author.id,
                    starboard_message_id=star_msg.id,
                    star_count=star_count,
                    is_new=False,
                )
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                pass
        else:
            try:
                posted = await star_channel.send(embed=embed)
                await self.bot.community_service.record_starboard_highlight(
                    source_message_id=msg.id,
                    guild_id=guild.id,
                    source_channel_id=src_channel.id,
                    author_id=msg.author.id,
                    starboard_message_id=posted.id,
                    star_count=star_count,
                    is_new=True,
                )
            except (discord.Forbidden, discord.HTTPException):
                pass

    # --- Birthdays ---
    @aniversario.command(name="definir", description="registra sua data de aniversário para receber parabéns e presente.")
    @app_commands.describe(dia="dia do nascimento (1 a 31)", mes="mês do nascimento (1 a 12)")
    async def aniversario_definir(
        self,
        interaction: discord.Interaction,
        dia: app_commands.Range[int, 1, 31],
        mes: app_commands.Range[int, 1, 12],
    ) -> None:
        await self.bot.community_service.set_birthday(interaction.user.id, dia, mes)
        await interaction.response.send_message(
            embed=success_embed(
                f"seu aniversário foi salvo para `{dia:02d}/{mes:02d}`!",
                title="aniversário registrado",
            ),
            ephemeral=True,
        )

    @aniversario.command(name="proximos", description="lista os aniversários cadastrados no servidor.")
    async def aniversario_proximos(self, interaction: discord.Interaction) -> None:
        rows = await self.bot.community_repo.list_all_birthdays()
        if not rows:
            await interaction.response.send_message(
                embed=info_embed("nenhum aniversário cadastrado ainda. use `/aniversario definir`!"),
                ephemeral=True,
            )
            return
        lines = [f"🎂 `{r.day:02d}/{r.month:02d}` · <@{r.user_id}>" for r in rows[:20]]
        await interaction.response.send_message(
            embed=info_embed("\n".join(lines), title="aniversários cadastrados")
        )

    # --- Giveaways ---
    @sorteio.command(name="criar", description="cria um sorteio interativo no canal atual (staff).")
    @app_commands.describe(
        premio="descrição do prêmio",
        duracao_minutos="duração em minutos (ex: 60 = 1 hora)",
        vencedores="quantidade de vencedores (padrão: 1)",
        moedas="prêmio automático em moedas da kurumi (opcional)",
    )
    async def sorteio_criar(
        self,
        interaction: discord.Interaction,
        premio: app_commands.Range[str, 1, 200],
        duracao_minutos: app_commands.Range[int, 1, 43200],
        vencedores: app_commands.Range[int, 1, 10] = 1,
        moedas: app_commands.Range[int, 0, 1_000_000] = 0,
    ) -> None:
        assert interaction.guild is not None
        if not await is_staff_member(self.bot.guild_repo, interaction.guild, interaction.user):
            await interaction.response.send_message(
                embed=error_embed("apenas a staff pode criar sorteios."), ephemeral=True
            )
            return
        if not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message(
                embed=error_embed("use este comando em um canal de texto."), ephemeral=True
            )
            return

        gw_id, ends_at = await self.bot.community_service.create_giveaway(
            guild_id=interaction.guild.id,
            channel_id=interaction.channel.id,
            host_id=interaction.user.id,
            prize=premio,
            duration_minutes=duracao_minutos,
            winners_count=vencedores,
            coin_reward=moedas,
        )
        coin_line = f"\nbônus automático · `+{moedas:,} moedas`" if moedas > 0 else ""
        embed = info_embed(
            f"prêmio · **{premio.lower()}**{coin_line}\n"
            f"vencedores · `{vencedores}` · termina em · `{duracao_minutos} min`\n"
            f"organizado por · {interaction.user.mention}",
            title=f"🎉 sorteio #{gw_id}",
            footer=f"encerra em {ends_at[:16].replace('T', ' ')} utc",
        )
        view = GiveawayJoinView(self.bot, gw_id)
        await interaction.response.send_message(embed=embed, view=view)
        msg = await interaction.original_response()
        await self.bot.community_repo.set_giveaway_message(gw_id, msg.id)

    # --- Suggestions ---
    @app_commands.command(name="sugestao", description="envia uma sugestão para a comunidade votar.")
    @app_commands.describe(ideia="descreva sua sugestão para o servidor")
    @app_commands.guild_only()
    async def sugestao(
        self,
        interaction: discord.Interaction,
        ideia: app_commands.Range[str, 5, 1000],
    ) -> None:
        assert interaction.guild is not None
        cfg = await self.bot.guild_repo.get(interaction.guild.id)
        target_ch: discord.TextChannel | None = None
        if cfg.suggestions_channel_id:
            ch = interaction.guild.get_channel(cfg.suggestions_channel_id)
            if isinstance(ch, discord.TextChannel):
                target_ch = ch
        if target_ch is None and isinstance(interaction.channel, discord.TextChannel):
            target_ch = interaction.channel
        if target_ch is None:
            await interaction.response.send_message(
                embed=error_embed("não foi possível localizar um canal de texto para a sugestão."),
                ephemeral=True,
            )
            return

        sug_id = await self.bot.community_repo.create_suggestion(
            guild_id=interaction.guild.id,
            channel_id=target_ch.id,
            author_id=interaction.user.id,
            content=ideia.strip().lower(),
        )
        embed = info_embed(
            f"{ideia.strip().lower()}\n\nstatus · `open` · votos · 👍 `0` · 👎 `0`",
            title=f"sugestão #{sug_id}",
            footer=f"enviada por {interaction.user.display_name.lower()}",
        )
        view = SuggestionVoteView(self.bot, sug_id)
        posted = await target_ch.send(embed=embed, view=view)
        await self.bot.community_repo.set_suggestion_message(sug_id, posted.id)
        await interaction.response.send_message(
            embed=success_embed(f"sugestão `#{sug_id}` enviada em {target_ch.mention}!"),
            ephemeral=True,
        )

    # --- Polls ---
    @enquete.command(name="criar", description="cria uma enquete com botões interativos.")
    @app_commands.describe(
        pergunta="pergunta da enquete",
        opcoes="opções separadas por vírgula (2 a 5 opções)",
        duracao_minutos="duração em minutos",
        multipla_escolha="permitir selecionar mais de uma opção (padrão: false)",
    )
    async def enquete_criar(
        self,
        interaction: discord.Interaction,
        pergunta: app_commands.Range[str, 3, 200],
        opcoes: app_commands.Range[str, 3, 400],
        duracao_minutos: app_commands.Range[int, 1, 43200] = 60,
        multipla_escolha: bool = False,
    ) -> None:
        assert interaction.guild is not None
        if not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message(
                embed=error_embed("use este comando em um canal de texto."), ephemeral=True
            )
            return

        parsed_opts = [o.strip() for o in opcoes.split(",") if o.strip()]
        poll_id, ends_at = await self.bot.community_service.create_poll(
            guild_id=interaction.guild.id,
            channel_id=interaction.channel.id,
            author_id=interaction.user.id,
            question=pergunta,
            options=parsed_opts,
            duration_minutes=duracao_minutos,
            multi_select=multipla_escolha,
        )
        lines = [f"`{i + 1}.` {opt.lower()} — `0 voto(s)`" for i, opt in enumerate(parsed_opts)]
        embed = info_embed(
            "\n".join(lines),
            title=f"enquete #{poll_id} · {pergunta.lower()}",
            footer=f"encerra em {ends_at[:16].replace('T', ' ')} utc",
        )
        view = PollVoteView(self.bot, poll_id, parsed_opts)
        await interaction.response.send_message(embed=embed, view=view)
        msg = await interaction.original_response()
        await self.bot.community_repo.set_poll_message(poll_id, msg.id)


async def setup(bot: KurumiBot) -> None:
    await bot.add_cog(Community(bot))
