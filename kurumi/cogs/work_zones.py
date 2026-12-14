from __future__ import annotations

import asyncio
import random
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from kurumi.ui.cards import ZoneCardData, render_zone_card
from kurumi.ui.embeds import error_embed, info_embed, success_embed
from kurumi.ui.views import SafeView

ZONE_CARD_FILENAME = "kurumi-zona.png"

if TYPE_CHECKING:
    from kurumi.core.bot import KurumiBot


class _ShiftAnswerButton(discord.ui.Button["WorkShiftView"]):
    def __init__(self, label: str, is_correct: bool) -> None:
        super().__init__(label=label, style=discord.ButtonStyle.secondary)
        self.is_correct = is_correct

    async def callback(self, interaction: discord.Interaction) -> None:
        assert self.view is not None
        view = self.view
        if interaction.user.id != view.user_id:
            await interaction.response.send_message(
                embed=error_embed("apenas quem iniciou o turno pode responder."), ephemeral=True
            )
            return

        await interaction.response.defer()
        res = await view.bot.activity_service.complete_shift(
            view.user_id, won=self.is_correct
        )
        view.stop()
        if res.won:
            embed = success_embed(
                f"turno excelente como **{res.job.name}**!\n"
                f"pagamento · `+{res.coins_earned:,} moedas` · sequência · `x{res.shift_chain}` · nv. profissão · `{res.job_level}`",
                title="turno concluído",
            )
        else:
            embed = info_embed(
                f"você errou o desafio, mas recebeu o pagamento parcial.\n"
                f"pagamento · `+{res.coins_earned:,} moedas` · sequência reiniciada · nv. profissão · `{res.job_level}`",
                title="turno finalizado",
            )
        await interaction.edit_original_response(embed=embed, view=None)


class WorkShiftView(SafeView):
    """Quick interactive button minigame for /trabalhar turno."""

    def __init__(self, bot: KurumiBot, user_id: int, options: list[tuple[str, bool]]) -> None:
        super().__init__(timeout=30.0)
        self.bot = bot
        self.user_id = user_id
        for label, is_correct in options:
            self.add_item(_ShiftAnswerButton(label, is_correct))


def _build_shift_challenge() -> tuple[str, list[tuple[str, bool]]]:
    a = random.randint(4, 19)
    b = random.randint(3, 15)
    ans = a + b
    distractors = {ans + random.choice([-4, -3, -2, -1, 1, 2, 3, 4]) for _ in range(8)}
    distractors.discard(ans)
    choices = [(str(ans), True)] + [(str(x), False) for x in list(distractors)[:3]]
    random.shuffle(choices)
    prompt = f"resolva rapidamente para completar o turno:\nquanto é **`{a} + {b}`**?"
    return prompt, choices


class WorkZones(commands.Cog):
    """Professions (/trabalhar), gathering zones (/minerar, /pescar, /coletar), and /craft."""

    trabalhar = app_commands.Group(
        name="trabalhar",
        description="gerencia sua profissão e turnos de trabalho.",
        guild_only=True,
    )

    def __init__(self, bot: KurumiBot) -> None:
        self.bot = bot

    async def _job_autocomplete(
        self, _interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        q = current.strip().lower()
        return [
            app_commands.Choice(
                name=f"{j.name} (base {j.base_pay} moedas · nv.{j.min_level}+)", value=j.job_id
            )
            for j in self.bot.catalogs.jobs.values()
            if q in j.job_id or q in j.name
        ][:25]

    async def _recipe_autocomplete(
        self, _interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        q = current.strip().lower()
        return [
            app_commands.Choice(name=f"{r.name} ({r.coin_cost:,} moedas)", value=r.recipe_id)
            for r in self.bot.catalogs.recipes.values()
            if q in r.recipe_id or q in r.name
        ][:25]

    @trabalhar.command(name="escolher", description="escolhe uma profissão para trabalhar.")
    @app_commands.describe(profissao="profissão desejada")
    @app_commands.autocomplete(profissao=_job_autocomplete)
    async def trabalhar_escolher(self, interaction: discord.Interaction, profissao: str) -> None:
        await interaction.response.defer(thinking=True)
        job = await self.bot.activity_service.apply_job(interaction.user.id, profissao)
        await interaction.followup.send(
            embed=success_embed(
                f"você foi contratado(a) como **{job.name}**!\n"
                f"{job.description}\nuse `/trabalhar turno` para começar.",
                title="profissão escolhida",
            )
        )

    @trabalhar.command(name="turno", description="executa um turno interativo na sua profissão.")
    async def trabalhar_turno(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True)
        job, job_lvl = await self.bot.activity_service.check_work_ready(interaction.user.id)
        prompt, options = _build_shift_challenge()
        view = WorkShiftView(self.bot, interaction.user.id, options)
        view.message = await interaction.followup.send(
            embed=info_embed(
                prompt,
                title=f"turno · {job.name} (nv. {job_lvl})",
                footer="você tem 30 segundos para responder",
            ),
            view=view,
            wait=True,
        )

    @trabalhar.command(name="status", description="exibe seu progresso na profissão atual.")
    async def trabalhar_status(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True)
        prof = await self.bot.activity_repo.get_profession(interaction.user.id)
        if prof is None:
            jobs_list = "\n".join(
                f"• **{j.name}** (`{j.job_id}`) — `{j.base_pay} moedas` (nv. `{j.min_level}+`)"
                for j in self.bot.catalogs.jobs.values()
            )
            await interaction.followup.send(
                embed=info_embed(
                    f"você ainda não tem profissão. escolha com `/trabalhar escolher`:\n\n{jobs_list}",
                    title="profissões disponíveis",
                ),
            )
            return

        job = self.bot.catalogs.jobs.get(prof.job_id)
        label = job.name if job else prof.job_id
        await interaction.followup.send(
            embed=info_embed(
                "\n".join(
                    [
                        f"profissão · **{label}**",
                        f"nível · `{prof.job_level}` · xp · `{prof.job_xp}/{100 * prof.job_level}`",
                        f"turnos concluídos · `{prof.shifts_total}` · sequência · `x{prof.shift_chain}`",
                    ]
                ),
                title="status de trabalho",
            )
        )

    async def _run_gather(
        self, interaction: discord.Interaction, activity: str, zona: str | None
    ) -> None:
        await interaction.response.defer(thinking=True)
        res = await self.bot.activity_service.gather(interaction.user.id, activity, zona)
        zone_id = getattr(res.zone, "zone_id", None) or zona or ""
        zone_activity = getattr(res.zone, "activity", None) or activity
        explorer_name = getattr(interaction.user, "display_name", str(interaction.user.id))
        card_data = ZoneCardData(
            zone_id=zone_id,
            zone_name=res.zone.name,
            activity=zone_activity,
            item_name=res.item_name,
            quantity=res.quantity,
            explorer_name=explorer_name,
        )
        buf = await asyncio.to_thread(render_zone_card, card_data)
        card_file = discord.File(fp=buf, filename=ZONE_CARD_FILENAME)
        embed = success_embed(
            f"você explorou **{res.zone.name}** e coletou `{res.quantity}x` **{res.item_name}**!",
            title=f"coleta · {res.zone.name}",
        )
        embed.set_image(url=f"attachment://{ZONE_CARD_FILENAME}")
        await interaction.followup.send(embed=embed, file=card_file)

    @app_commands.command(name="minerar", description="minera recursos em uma zona de mineração.")
    @app_commands.describe(zona="zona de mineração (opcional)")
    @app_commands.choices(
        zona=[
            app_commands.Choice(name="mina de pedra (picareta de madeira)", value="mina_pedra"),
            app_commands.Choice(name="caverna carmesim (picareta de ferro)", value="caverna_carmesim"),
        ]
    )
    @app_commands.guild_only()
    async def minerar(
        self, interaction: discord.Interaction, zona: app_commands.Choice[str] | None = None
    ) -> None:
        await self._run_gather(interaction, "mine", zona.value if zona else None)

    @app_commands.command(name="pescar", description="pesca itens em uma zona de pesca.")
    @app_commands.describe(zona="zona de pesca (opcional)")
    @app_commands.choices(
        zona=[
            app_commands.Choice(name="lago sereno (vara simples)", value="lago_sereno"),
            app_commands.Choice(name="mar de neblina (vara de bambu)", value="mar_neblina"),
        ]
    )
    @app_commands.guild_only()
    async def pescar(
        self, interaction: discord.Interaction, zona: app_commands.Choice[str] | None = None
    ) -> None:
        await self._run_gather(interaction, "fish", zona.value if zona else None)

    @app_commands.command(name="coletar", description="coleta ervas e flores no bosque da lua.")
    @app_commands.guild_only()
    async def coletar(self, interaction: discord.Interaction) -> None:
        await self._run_gather(interaction, "forage", "bosque_lua")

    @app_commands.command(name="craft", description="forja itens usando materiais coletados e moedas.")
    @app_commands.describe(receita="receita para forjar (deixe vazio para listar todas)")
    @app_commands.autocomplete(receita=_recipe_autocomplete)
    @app_commands.guild_only()
    async def craft(
        self, interaction: discord.Interaction, receita: str | None = None
    ) -> None:
        if not receita:
            lines: list[str] = []
            for r in self.bot.catalogs.recipes.values():
                ings = ", ".join(f"`{qty}x` {iid}" for iid, qty in r.ingredients.items())
                lines.append(
                    f"• **{r.name}** (`{r.recipe_id}`) — `{r.coin_cost:,} moedas` + {ings}\n  {r.description}"
                )
            await interaction.response.send_message(
                embed=info_embed(
                    "\n".join(lines),
                    title="receitas da forja",
                    footer="use /craft receita:<nome> para forjar",
                )
            )
            return

        await interaction.response.defer(thinking=True)
        res = await self.bot.activity_service.craft(interaction.user.id, receita)
        await interaction.followup.send(
            embed=success_embed(
                f"você forjou `{res.recipe.output_qty}x` **{res.output_name}**!",
                title="forja concluída",
            )
        )


async def setup(bot: KurumiBot) -> None:
    await bot.add_cog(WorkZones(bot))
