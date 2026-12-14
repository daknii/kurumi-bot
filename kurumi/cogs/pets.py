from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from kurumi.db.repositories.pet_repo import PetRecord
from kurumi.ui.cards import PetCardData, render_pet_card
from kurumi.ui.embeds import error_embed, info_embed, success_embed
from kurumi.ui.views import SafeView

if TYPE_CHECKING:
    from kurumi.core.bot import KurumiBot

PET_CARD_FILENAME = "kurumi-pet.png"


def _bar(val: int, width: int = 8) -> str:
    filled = round(min(100, max(0, val)) / 100 * width)
    return "█" * filled + "░" * (width - filled)


def _pet_embed(bot: KurumiBot, pet: PetRecord, *, with_image: bool = True) -> discord.Embed:
    stars_str = "★" * pet.stars + "☆" * (5 - pet.stars)
    lines = [
        f"id · `#{pet.id}` · raridade · `{pet.rarity}` · `{stars_str}`",
        f"nível · `{pet.level}/{pet.max_level}` · xp · `{pet.xp}/{60 * pet.level}` · status · `{pet.status}`",
        f"carinho · `{_bar(pet.affection)}` `{pet.affection}%`",
        f"fome · `{_bar(pet.hunger)}` `{pet.hunger}%`",
        f"energia · `{_bar(pet.energy)}` `{pet.energy}%`",
        (
            f"atributos · atk `{pet.total_atk}` · def `{pet.total_def}` · "
            f"caça `{pet.total_hunt}` · res `{pet.total_end}` "
            f"(pontos livres: `{pet.unspent_train_points}`)"
        ),
    ]
    embed = info_embed(
        "\n".join(lines),
        title=bot.pet_service.species_display(pet),
        footer="use os botões abaixo para cuidar ou explorar",
    )
    if with_image:
        embed.set_image(url=f"attachment://{PET_CARD_FILENAME}")
    return embed


async def _build_pet_payload(bot: KurumiBot, pet: PetRecord) -> tuple[discord.Embed, discord.File]:
    species_map = getattr(getattr(bot, "catalogs", None), "pets", {})
    sp = species_map.get(pet.species_id)
    species_name = sp.name if sp is not None else pet.species_id
    display_name = pet.nickname.strip() if pet.nickname else species_name
    card_data = PetCardData(
        pet_id=pet.id,
        species_id=pet.species_id,
        species_name=species_name,
        display_name=display_name,
        rarity=pet.rarity,
        stars=pet.stars,
        level=pet.level,
        max_level=pet.max_level,
        xp=pet.xp,
        xp_next=max(1, 60 * pet.level),
        status=pet.status,
        affection=pet.affection,
        hunger=pet.hunger,
        energy=pet.energy,
        atk=pet.total_atk,
        defense=pet.total_def,
        hunt=pet.total_hunt,
        endurance=pet.total_end,
        unspent_train_points=pet.unspent_train_points,
    )
    buf = await asyncio.to_thread(render_pet_card, card_data)
    embed = _pet_embed(bot, pet, with_image=True)
    return embed, discord.File(fp=buf, filename=PET_CARD_FILENAME)


class PetCareView(SafeView):
    def __init__(self, bot: KurumiBot, owner_id: int) -> None:
        super().__init__(timeout=180.0)
        self.bot = bot
        self.owner_id = owner_id

    async def _guard(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                embed=error_embed("apenas o dono pode interagir com este pet."), ephemeral=True
            )
            return False
        return True

    async def _do_care(self, interaction: discord.Interaction, action: str) -> None:
        if not await self._guard(interaction):
            return
        await interaction.response.defer()
        res = await self.bot.pet_service.care_pet(self.owner_id, action)
        embed, card_file = await _build_pet_payload(self.bot, res.pet)
        await interaction.edit_original_response(
            embed=embed, attachments=[card_file], view=self
        )

    @discord.ui.button(label="alimentar", style=discord.ButtonStyle.success)
    async def feed_btn(
        self, interaction: discord.Interaction, _btn: discord.ui.Button[PetCareView]
    ) -> None:
        await self._do_care(interaction, "feed")

    @discord.ui.button(label="brincar", style=discord.ButtonStyle.primary)
    async def play_btn(
        self, interaction: discord.Interaction, _btn: discord.ui.Button[PetCareView]
    ) -> None:
        await self._do_care(interaction, "play")

    @discord.ui.button(label="descansar", style=discord.ButtonStyle.secondary)
    async def rest_btn(
        self, interaction: discord.Interaction, _btn: discord.ui.Button[PetCareView]
    ) -> None:
        await self._do_care(interaction, "rest")

    @discord.ui.button(label="explorar (20m)", style=discord.ButtonStyle.secondary)
    async def explore_btn(
        self, interaction: discord.Interaction, _btn: discord.ui.Button[PetCareView]
    ) -> None:
        if not await self._guard(interaction):
            return
        assert interaction.guild is not None
        await interaction.response.defer()
        exp_id, _ = await self.bot.pet_service.start_solo_exploration(
            guild_id=interaction.guild.id,
            channel_id=interaction.channel_id or 0,
            user_id=self.owner_id,
        )
        pet = await self.bot.pet_repo.get_active_pet(self.owner_id)
        if pet:
            embed, card_file = await _build_pet_payload(self.bot, pet)
            await interaction.edit_original_response(
                embed=embed, attachments=[card_file], view=None
            )
        await interaction.followup.send(
            embed=success_embed(
                f"exploração solo `#{exp_id}` iniciada! seu pet voltará em `20 minutos` com recompensas."
            ),
            ephemeral=True,
        )


class GroupAdventureLobbyView(SafeView):
    def __init__(self, bot: KurumiBot, expedition_id: int, leader_id: int) -> None:
        super().__init__(timeout=300.0)
        self.bot = bot
        self.expedition_id = expedition_id
        self.leader_id = leader_id

    @discord.ui.button(label="entrar com pet", style=discord.ButtonStyle.primary)
    async def join_btn(
        self, interaction: discord.Interaction, _btn: discord.ui.Button[GroupAdventureLobbyView]
    ) -> None:
        await interaction.response.defer(thinking=True)
        count = await self.bot.pet_service.join_group_lobby(
            self.expedition_id, interaction.user.id
        )
        await interaction.followup.send(
            embed=success_embed(
                f"{interaction.user.mention} entrou na aventura `#{self.expedition_id}`! grupo: `{count}/6`."
            )
        )

    @discord.ui.button(label="iniciar aventura", style=discord.ButtonStyle.success)
    async def start_btn(
        self, interaction: discord.Interaction, _btn: discord.ui.Button[GroupAdventureLobbyView]
    ) -> None:
        await interaction.response.defer()
        await self.bot.pet_service.start_group_adventure(self.expedition_id, interaction.user.id)
        self.stop()
        await interaction.edit_original_response(
            embed=success_embed(
                f"aventura em grupo `#{self.expedition_id}` iniciada! o grupo retornará em `45 minutos` com bônus de equipe.",
                title="🐾 aventura em andamento",
            ),
            view=None,
        )


class PetDuelAcceptView(SafeView):
    def __init__(self, bot: KurumiBot, challenger_id: int, target_id: int, wager: int) -> None:
        super().__init__(timeout=120.0)
        self.bot = bot
        self.challenger_id = challenger_id
        self.target_id = target_id
        self.wager = wager

    @discord.ui.button(label="aceitar duelo", style=discord.ButtonStyle.success)
    async def accept_btn(
        self, interaction: discord.Interaction, _btn: discord.ui.Button[PetDuelAcceptView]
    ) -> None:
        if interaction.user.id != self.target_id:
            await interaction.response.send_message(
                embed=error_embed("apenas o membro desafiado pode aceitar."), ephemeral=True
            )
            return
        await interaction.response.defer()
        res = await self.bot.pet_service.duel_pets(
            self.challenger_id, self.target_id, wager=self.wager
        )
        self.stop()
        wager_line = f"\naposta transferida · `{res.wager:,} moedas`" if res.wager > 0 else ""
        await interaction.edit_original_response(
            embed=success_embed(
                f"vencedor · <@{res.winner_id}> ({res.winner_pet_name})\n"
                f"adversário · <@{res.loser_id}> ({res.loser_pet_name})\n"
                f"{res.rounds_summary}{wager_line}",
                title="⚔️ resultado do duelo de pets",
            ),
            view=None,
        )

    @discord.ui.button(label="recusar", style=discord.ButtonStyle.danger)
    async def decline_btn(
        self, interaction: discord.Interaction, _btn: discord.ui.Button[PetDuelAcceptView]
    ) -> None:
        if interaction.user.id != self.target_id:
            await interaction.response.send_message(
                embed=error_embed("apenas o membro desafiado pode recusar."), ephemeral=True
            )
            return
        self.stop()
        await interaction.response.edit_message(
            embed=info_embed("duelo recusado.", title="⚔️ duelo cancelado"), view=None
        )


class Pets(commands.Cog):
    """Collectible pets, timed incubation, bestiary, care, training, co-op adventures, and duels."""

    ovo = app_commands.Group(name="ovo", description="incuba ovos para chocar novos pets.", guild_only=True)
    pet = app_commands.Group(name="pet", description="cuide, treine e aventure-se com seus pets.", guild_only=True)

    def __init__(self, bot: KurumiBot) -> None:
        self.bot = bot

    @ovo.command(name="incubar", description="coloca um ovo na incubadora (choca em 30 minutos).")
    @app_commands.choices(
        tipo=[
            app_commands.Choice(name="ovo básico (ovo_basico)", value="ovo_basico"),
            app_commands.Choice(name="ovo místico (ovo_mistico)", value="ovo_mistico"),
        ]
    )
    async def ovo_incubar(
        self, interaction: discord.Interaction, tipo: app_commands.Choice[str]
    ) -> None:
        await interaction.response.defer(thinking=True)
        inc_id, _ = await self.bot.pet_service.start_incubation(
            interaction.user.id, tipo.value, channel_id=interaction.channel_id
        )
        await interaction.followup.send(
            embed=success_embed(
                f"incubação `#{inc_id}` iniciada com **{tipo.value}**!\n"
                "seu pet nascerá em `30 minutos` (você será avisado neste canal).",
                title="🥚 incubação iniciada",
            )
        )

    @pet.command(name="ver", description="exibe seu pet ativo e botões de cuidado/exploração.")
    async def pet_ver(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True)
        pet = await self.bot.pet_repo.get_active_pet(interaction.user.id)
        if pet is None:
            await interaction.followup.send(
                embed=info_embed(
                    "você ainda não possui um pet ativo. compre um ovo e uma incubadora na `/loja` e use `/ovo incubar`!",
                    title="sem pet ativo",
                ),
            )
            return
        embed, card_file = await _build_pet_payload(self.bot, pet)
        view = PetCareView(self.bot, interaction.user.id) if pet.status == "idle" else None
        if view is not None:
            view.message = await interaction.followup.send(
                embed=embed, file=card_file, view=view, wait=True
            )
        else:
            await interaction.followup.send(embed=embed, file=card_file)

    @pet.command(name="colecao", description="lista todos os pets da sua coleção.")
    async def pet_colecao(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True)
        pets = await self.bot.pet_repo.list_pets(interaction.user.id)
        if not pets:
            await interaction.followup.send(
                embed=info_embed("sua coleção de pets está vazia.", title="coleção de pets"),
            )
            return
        lines = [
            f"`#{p.id}` · {self.bot.pet_service.species_display(p)} — nv. `{p.level}` (`{p.rarity}`)"
            + (" · **ativo**" if p.is_active else "")
            for p in pets[:20]
        ]
        await interaction.followup.send(
            embed=info_embed(
                "\n".join(lines),
                title="sua coleção de pets",
                footer="use /pet ativar <id> para trocar o pet ativo",
            )
        )

    @pet.command(name="ativar", description="define qual pet da coleção fica ativo.")
    @app_commands.describe(pet_id="id numérico do pet (veja em /pet colecao)")
    async def pet_ativar(self, interaction: discord.Interaction, pet_id: int) -> None:
        await interaction.response.defer(thinking=True)
        pet = await self.bot.pet_service.set_active_pet(interaction.user.id, pet_id)
        await interaction.followup.send(
            embed=success_embed(
                f"{self.bot.pet_service.species_display(pet)} (`#{pet.id}`) agora é seu pet ativo!",
                title="pet ativado",
            )
        )

    @pet.command(name="renomear", description="define um apelido para um pet da sua coleção.")
    @app_commands.describe(pet_id="id numérico do pet", nome="novo apelido (1 a 24 caracteres)")
    async def pet_renomear(
        self,
        interaction: discord.Interaction,
        pet_id: int,
        nome: app_commands.Range[str, 1, 24],
    ) -> None:
        await interaction.response.defer(thinking=True)
        cleaned = " ".join(nome.strip().lower().split())
        ok = await self.bot.pet_repo.rename_pet(interaction.user.id, pet_id, cleaned)
        if not ok:
            await interaction.followup.send(
                embed=error_embed(f"pet `#{pet_id}` não encontrado na sua coleção."),
            )
            return
        await interaction.followup.send(
            embed=success_embed(f"pet `#{pet_id}` renomeado para **{cleaned}**!", title="pet renomeado")
        )

    @pet.command(name="treinar", description="gasta 1 ponto de treino em um atributo do pet ativo.")
    @app_commands.choices(
        atributo=[
            app_commands.Choice(name="ataque", value="ataque"),
            app_commands.Choice(name="defesa", value="defesa"),
            app_commands.Choice(name="caça", value="caca"),
            app_commands.Choice(name="resistência", value="resistencia"),
        ]
    )
    async def pet_treinar(
        self, interaction: discord.Interaction, atributo: app_commands.Choice[str]
    ) -> None:
        await interaction.response.defer(thinking=True)
        pet = await self.bot.pet_service.train_pet(interaction.user.id, atributo.value)
        await interaction.followup.send(
            embed=success_embed(
                f"+1 em **{atributo.name}** para {self.bot.pet_service.species_display(pet)}! "
                f"(pontos restantes: `{pet.unspent_train_points}`)",
                title="treino concluído",
            )
        )

    @pet.command(name="ascender", description="usa uma estrela_ascensao para elevar o teto de nível do pet ativo.")
    async def pet_ascender(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True)
        pet = await self.bot.pet_service.ascend_pet(interaction.user.id)
        await interaction.followup.send(
            embed=success_embed(
                f"{self.bot.pet_service.species_display(pet)} ascendeu para `{pet.stars}★`!\n"
                f"novo nível máximo · `{pet.max_level}`",
                title="✨ ascensão concluída",
            )
        )

    @pet.command(name="aventura", description="abre um lobby de aventura cooperativa em grupo (2 a 6 membros).")
    async def pet_aventura(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        await interaction.response.defer(thinking=True)
        exp_id = await self.bot.pet_service.create_group_lobby(
            guild_id=interaction.guild.id,
            channel_id=interaction.channel_id or 0,
            leader_id=interaction.user.id,
        )
        view = GroupAdventureLobbyView(self.bot, exp_id, interaction.user.id)
        view.message = await interaction.followup.send(
            embed=info_embed(
                f"líder · {interaction.user.mention} · grupo · `1/6`\n"
                "cada membro diferente aumenta o bônus de recompensas em `+15%`!\n"
                "cliquem em **entrar com pet** e o líder inicia quando houver 2+ membros.",
                title=f"🐾 lobby de aventura #{exp_id}",
            ),
            view=view,
            wait=True,
        )

    @pet.command(name="duelo", description="desafia o pet ativo de outro membro para um duelo amigável.")
    @app_commands.describe(membro="adversário", aposta="aposta opcional em moedas (0 a 10000)")
    async def pet_duelo(
        self,
        interaction: discord.Interaction,
        membro: discord.Member,
        aposta: app_commands.Range[int, 0, 10_000] = 0,
    ) -> None:
        if membro.bot or membro.id == interaction.user.id:
            await interaction.response.send_message(
                embed=error_embed("escolha outro membro válido para duelar."), ephemeral=True
            )
            return
        wager_text = f"\naposta · `{aposta:,} moedas`" if aposta > 0 else ""
        view = PetDuelAcceptView(self.bot, interaction.user.id, membro.id, aposta)
        await interaction.response.send_message(
            content=membro.mention,
            embed=info_embed(
                f"{interaction.user.mention} desafiou {membro.mention} para um duelo de pets!{wager_text}",
                title="⚔️ desafio de duelo",
            ),
            view=view,
        )
        view.message = await interaction.original_response()

    @app_commands.command(name="bestiario", description="exibe seu progresso de descoberta de espécies de pets.")
    @app_commands.guild_only()
    async def bestiario(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True)
        entries = {e.species_id: e for e in await self.bot.pet_repo.get_bestiary(interaction.user.id)}
        total_species = len(self.bot.catalogs.pets)
        discovered = len(entries)
        pct = round((discovered / max(1, total_species)) * 100)

        lines: list[str] = []
        for sp in self.bot.catalogs.pets.values():
            entry = entries.get(sp.species_id)
            if entry is not None:
                shiny = " ✨" if entry.has_shiny else ""
                lines.append(f"{sp.emoji} **{sp.name}** (`{sp.rarity}`){shiny} — x{entry.times_hatched}")
            else:
                lines.append(f"❔ `???` (`{sp.rarity}`)")

        await interaction.followup.send(
            embed=info_embed(
                "\n".join(lines),
                title=f"bestiário · {discovered}/{total_species} ({pct}%)",
            )
        )


async def setup(bot: KurumiBot) -> None:
    await bot.add_cog(Pets(bot))
