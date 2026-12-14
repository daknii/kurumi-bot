from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from kurumi.services.leveling_service import xp_for_next_level
from kurumi.ui.cards.profile_card import KurumiProfileCardData, render_profile_card
from kurumi.ui.embeds import error_embed, info_embed, normalize_hex_color, success_embed
from kurumi.ui.media import (
    create_safe_http_session,
    fetch_image_bytes,
    validate_static_https_url,
)
from kurumi.ui.views import SafeModal

if TYPE_CHECKING:
    from kurumi.core.bot import KurumiBot


class ProfileEditModal(SafeModal, title="editar perfil"):
    """Modal for customizing Kurumi profile bio, accent color, and banner URL."""

    def __init__(
        self,
        bot: KurumiBot,
        *,
        current_bio: str = "",
        current_color: str = "",
        current_banner: str = "",
    ) -> None:
        super().__init__()
        self.bot = bot

        self.bio_input: discord.ui.TextInput[ProfileEditModal] = discord.ui.TextInput(
            label="bio / sobre mim (opcional)",
            placeholder="escreva uma frase curta sobre você...",
            style=discord.TextStyle.paragraph,
            default=current_bio,
            max_length=180,
            required=False,
        )
        self.color_input: discord.ui.TextInput[ProfileEditModal] = discord.ui.TextInput(
            label="cor de destaque hex (opcional)",
            placeholder="#d64550 (vazio = padrão)",
            default=current_color,
            max_length=7,
            required=False,
        )
        self.banner_input: discord.ui.TextInput[ProfileEditModal] = discord.ui.TextInput(
            label="url do banner https (opcional)",
            placeholder="https://exemplo.com/banner.png",
            default=current_banner,
            max_length=512,
            required=False,
        )
        self.add_item(self.bio_input)
        self.add_item(self.color_input)
        self.add_item(self.banner_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        color = normalize_hex_color(self.color_input.value)
        if color is None:
            await interaction.response.send_message(
                embed=error_embed("cor hex inválida. use o formato `#d64550` ou deixe vazio."),
                ephemeral=True,
            )
            return

        banner = self.banner_input.value.strip()
        if banner and validate_static_https_url(banner) is None:
            await interaction.response.send_message(
                embed=error_embed("url de banner inválida. informe um link público iniciado por `https://`."),
                ephemeral=True,
            )
            return

        bio = " ".join(self.bio_input.value.strip().split())
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.bot.user_repo.update_profile(
            interaction.user.id,
            bio=bio,
            accent_color=color,
            banner_url=banner,
        )
        await interaction.followup.send(
            embed=success_embed(
                "\n".join(
                    [
                        f"bio · {bio.lower() if bio else 'padrão (vazia)'}",
                        f"cor · `{color.lower()}`" if color else "cor · padrão kurumi",
                        "banner · definido" if banner else "banner · padrão",
                    ]
                ),
                title="perfil atualizado",
                footer="use /perfil para visualizar seu card",
            ),
            ephemeral=True,
        )


class Profile(commands.Cog):
    """Member PNG profile cards, customization modal, and achievements."""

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

    @app_commands.command(name="perfil", description="exibe o card de perfil em imagem de um membro.")
    @app_commands.describe(membro="membro para visualizar o perfil (opcional)")
    @app_commands.guild_only()
    async def perfil(
        self,
        interaction: discord.Interaction,
        membro: discord.Member | None = None,
    ) -> None:
        target = membro or interaction.user
        await interaction.response.defer(thinking=True)

        profile = await self.bot.user_repo.get_profile(target.id)
        prog = await self.bot.user_repo.get_progression(target.id)
        rank_pos = await self.bot.user_repo.get_xp_rank(target.id)
        wallet = await self.bot.economy_repo.get_wallet(target.id)
        unlocked = await self.bot.user_repo.get_achievements(target.id)
        staff_badges = await self.bot.user_repo.get_badges(target.id)
        active_pet = await self.bot.pet_repo.get_active_pet(target.id)
        pet_label = ""
        if active_pet is not None:
            sp = self.bot.catalogs.pets.get(active_pet.species_id)
            pname = active_pet.nickname.strip() or (sp.name if sp else active_pet.species_id)
            pet_label = f"{pname} nv.{active_pet.level}"

        ach_names = [b.name for b in staff_badges] + [
            self.bot.catalogs.achievements[a.achievement_id].name
            for a in unlocked
            if a.achievement_id in self.bot.catalogs.achievements
        ]

        session = await self._get_session()
        avatar_bytes, banner_bytes = await asyncio.gather(
            fetch_image_bytes(session, target.display_avatar.with_size(256).url),
            fetch_image_bytes(session, profile.banner_url or None),
        )

        card_data = KurumiProfileCardData(
            display_name=target.display_name,
            username=target.name,
            title=profile.active_title or "membro",
            bio=profile.bio,
            accent_hex=profile.accent_color or "#D64550",
            level=prog.level,
            xp=prog.xp,
            xp_next=xp_for_next_level(prog.level),
            rank_pos=rank_pos,
            wallet_coins=wallet.wallet_balance,
            bank_coins=wallet.bank_balance,
            daily_streak=prog.daily_streak,
            active_pet_label=pet_label,
            achievements=ach_names,
            avatar_bytes=avatar_bytes,
            banner_bytes=banner_bytes,
        )

        buf = await asyncio.to_thread(render_profile_card, card_data)
        await interaction.followup.send(file=discord.File(fp=buf, filename=f"kurumi-perfil-{target.id}.png"))

    @app_commands.command(name="editar-perfil", description="personaliza sua bio, cor de destaque e banner do /perfil.")
    @app_commands.guild_only()
    async def editar_perfil(self, interaction: discord.Interaction) -> None:
        current_bio = ""
        current_color = ""
        current_banner = ""
        try:
            profile = await asyncio.wait_for(
                self.bot.user_repo.get_profile(interaction.user.id),
                timeout=1.8,
            )
            current_bio = profile.bio
            current_color = profile.accent_color
            current_banner = profile.banner_url
        except TimeoutError:
            pass
        await interaction.response.send_modal(
            ProfileEditModal(
                self.bot,
                current_bio=current_bio,
                current_color=current_color,
                current_banner=current_banner,
            )
        )

    @app_commands.command(name="conquistas", description="lista as conquistas desbloqueadas de um membro.")
    @app_commands.describe(membro="membro para consultar as conquistas (opcional)")
    @app_commands.guild_only()
    async def conquistas(
        self,
        interaction: discord.Interaction,
        membro: discord.Member | None = None,
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        target = membro or interaction.user
        unlocked = await self.bot.user_repo.get_achievements(target.id)
        unlocked_ids = {a.achievement_id for a in unlocked}

        lines: list[str] = []
        for ach in self.bot.catalogs.achievements.values():
            icon = "✦" if ach.achievement_id in unlocked_ids else "✧"
            status = "desbloqueada" if ach.achievement_id in unlocked_ids else "bloqueada"
            lines.append(f"{icon} **{ach.name}** (`{status}`) — {ach.description}")

        await interaction.followup.send(
            embed=info_embed(
                "\n".join(lines),
                title=f"conquistas · {target.display_name.lower()}",
                footer=f"{len(unlocked_ids)}/{len(self.bot.catalogs.achievements)} desbloqueadas",
            ),
            ephemeral=True,
        )


async def setup(bot: KurumiBot) -> None:
    await bot.add_cog(Profile(bot))
