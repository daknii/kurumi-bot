from __future__ import annotations

import contextlib
import logging
from typing import TYPE_CHECKING

import discord
from discord.ext import commands, tasks

from kurumi.services.community_service import BIRTHDAY_COIN_GIFT
from kurumi.ui.embeds import info_embed, success_embed

if TYPE_CHECKING:
    from kurumi.core.bot import KurumiBot

logger = logging.getLogger("kurumi.cogs.scheduler")


class Scheduler(commands.Cog):
    """Restart-safe DB-backed background scheduler for giveaways, polls, and birthdays."""

    def __init__(self, bot: KurumiBot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        self._tick.start()

    async def cog_unload(self) -> None:
        if self._tick.is_running():
            self._tick.cancel()

    @tasks.loop(seconds=30.0)
    async def _tick(self) -> None:
        try:
            await self._process_giveaways()
            await self._process_polls()
            await self._process_birthdays()
            await self._process_lotteries()
            await self._process_incubations()
            await self._process_expeditions()
        except Exception:
            logger.exception("Unhandled error in Scheduler tick.")

    @_tick.before_loop
    async def _before_tick(self) -> None:
        await self.bot.wait_until_ready()

    async def _process_giveaways(self) -> None:
        ended = await self.bot.community_service.finalize_due_giveaways()
        for res in ended:
            guild = self.bot.get_guild(res.giveaway.guild_id)
            if guild is None:
                continue
            ch = guild.get_channel(res.giveaway.channel_id)
            if not isinstance(ch, discord.TextChannel):
                continue

            if res.winner_ids:
                winners_str = ", ".join(f"<@{uid}>" for uid in res.winner_ids)
                coin_note = (
                    f"\nprêmio automático de `+{res.giveaway.coin_reward:,} moedas` entregue!"
                    if res.giveaway.coin_reward > 0
                    else ""
                )
                desc = (
                    f"prêmio · **{res.giveaway.prize.lower()}**\n"
                    f"vencedor(es) · {winners_str}\n"
                    f"participantes · `{res.total_entries}`{coin_note}"
                )
            else:
                desc = (
                    f"prêmio · **{res.giveaway.prize.lower()}**\n"
                    "ninguém participou do sorteio."
                )
            with contextlib.suppress(discord.Forbidden, discord.HTTPException):
                await ch.send(embed=success_embed(desc, title=f"🎉 sorteio #{res.giveaway.id} encerrado"))

    async def _process_polls(self) -> None:
        ended = await self.bot.community_service.finalize_due_polls()
        for res in ended:
            guild = self.bot.get_guild(res.poll.guild_id)
            if guild is None:
                continue
            ch = guild.get_channel(res.poll.channel_id)
            if not isinstance(ch, discord.TextChannel):
                continue

            lines: list[str] = []
            for i, opt in enumerate(res.poll.options):
                cnt = res.tally.get(i, 0)
                pct = round((cnt / res.total_votes) * 100) if res.total_votes > 0 else 0
                lines.append(f"`{i + 1}.` {opt.lower()} — `{cnt} voto(s)` (`{pct}%`)")

            with contextlib.suppress(discord.Forbidden, discord.HTTPException):
                await ch.send(
                    embed=info_embed(
                        "\n".join(lines),
                        title=f"resultado · enquete #{res.poll.id} ({res.poll.question.lower()})",
                        footer=f"total de votos · {res.total_votes}",
                    )
                )

    async def _process_birthdays(self) -> None:
        celebrated = await self.bot.community_service.process_todays_birthdays()
        if not celebrated:
            return
        for guild in self.bot.guilds:
            cfg = await self.bot.guild_repo.get(guild.id)
            if not cfg.birthday_channel_id:
                continue
            ch = guild.get_channel(cfg.birthday_channel_id)
            if not isinstance(ch, discord.TextChannel):
                continue
            mentions = ", ".join(f"<@{uid}>" for uid in celebrated if guild.get_member(uid))
            if not mentions:
                continue
            with contextlib.suppress(discord.Forbidden, discord.HTTPException):
                await ch.send(
                    embed=success_embed(
                        f"feliz aniversário para {mentions}! 🎂\n"
                        f"presente da kurumi · `+{BIRTHDAY_COIN_GIFT:,} moedas` entregues na carteira!",
                        title="🎉 feliz aniversário!",
                        footer=guild.name.lower(),
                    )
                )

    async def _process_lotteries(self) -> None:
        draws = await self.bot.activity_service.finalize_due_lotteries()
        for draw in draws:
            guild = self.bot.get_guild(draw.round_record.guild_id)
            if guild is None:
                continue
            cfg = await self.bot.guild_repo.get(guild.id)
            channel_id = cfg.log_channel_id or cfg.levelup_channel_id
            if not channel_id:
                continue
            ch = guild.get_channel(channel_id)
            if not isinstance(ch, discord.TextChannel):
                continue

            if draw.winner_id is not None:
                desc = (
                    f"vencedor · <@{draw.winner_id}>\n"
                    f"prêmio acumulado · `+{draw.round_record.pot:,} moedas`\n"
                    f"bilhetes vendidos · `{draw.total_tickets}`"
                )
            else:
                desc = "nenhum bilhete foi comprado nesta rodada."

            with contextlib.suppress(discord.Forbidden, discord.HTTPException):
                await ch.send(
                    embed=success_embed(
                        desc,
                        title=f"🎟️ resultado da loteria #{draw.round_record.id}",
                        footer=guild.name.lower(),
                    )
                )

    async def _process_incubations(self) -> None:
        hatched = await self.bot.pet_service.finalize_due_incubations()
        for res in hatched:
            if not res.channel_id:
                continue
            ch = self.bot.get_channel(res.channel_id)
            if not isinstance(ch, discord.TextChannel):
                continue
            shiny = " ✨ **shiny!**" if res.is_shiny else ""
            with contextlib.suppress(discord.Forbidden, discord.HTTPException):
                await ch.send(
                    embed=success_embed(
                        f"<@{res.user_id}> seu ovo chocou!\n"
                        f"nasceu {res.species.emoji} **{res.species.name}** (`{res.species.rarity}`){shiny} — id `#{res.pet_id}`.\n"
                        "use `/pet ver` para cuidar do seu companheiro!",
                        title="🥚 ovo chocado!",
                    )
                )

    async def _process_expeditions(self) -> None:
        completed = await self.bot.pet_service.finalize_due_expeditions()
        for summary in completed:
            guild = self.bot.get_guild(summary.expedition.guild_id)
            if guild is None:
                continue
            ch = guild.get_channel(summary.expedition.channel_id)
            if not isinstance(ch, discord.TextChannel):
                continue
            lines = [
                f"• <@{uid}> — `+{coins:,} moedas` + `{qty}x {item_id}`"
                for uid, (coins, item_id, qty) in summary.rewards_by_user.items()
            ]
            label = "aventura em grupo" if summary.expedition.kind == "group" else "exploração solo"
            with contextlib.suppress(discord.Forbidden, discord.HTTPException):
                await ch.send(
                    embed=success_embed(
                        "\n".join(lines),
                        title=f"🐾 {label} #{summary.expedition.id} concluída!",
                        footer=guild.name.lower(),
                    )
                )


async def setup(bot: KurumiBot) -> None:
    await bot.add_cog(Scheduler(bot))
