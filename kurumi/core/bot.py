from __future__ import annotations

import contextlib
import logging
from pathlib import Path
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands, tasks

from kurumi.core.config import Settings
from kurumi.core.errors import KurumiError
from kurumi.core.events import ReliableEventBus
from kurumi.core.locks import LockManager
from kurumi.core.sync import sync_command_tree
from kurumi.data.loader import CatalogRegistry
from kurumi.db.engine import Database
from kurumi.db.interfaces import DatabaseProtocol
from kurumi.db.migrator import Migrator
from kurumi.db.pg_engine import PostgresDatabase
from kurumi.db.repositories.activity_repo import ActivityRepository
from kurumi.db.repositories.community_repo import CommunityRepository
from kurumi.db.repositories.economy_repo import EconomyRepository
from kurumi.db.repositories.event_repo import EventOutboxRepository
from kurumi.db.repositories.game_repo import GameRepository
from kurumi.db.repositories.guild_repo import GuildSettingsRepository
from kurumi.db.repositories.pet_repo import PetRepository
from kurumi.db.repositories.social_repo import SocialRepository
from kurumi.db.repositories.user_repo import UserRepository
from kurumi.services.achievement_service import AchievementService
from kurumi.services.activity_service import ActivityService
from kurumi.services.community_service import CommunityService
from kurumi.services.economy_service import EconomyService
from kurumi.services.game_service import GameService
from kurumi.services.leveling_service import LevelingService
from kurumi.services.pet_service import PetService
from kurumi.services.quest_service import QuestService
from kurumi.services.shop_service import ShopService
from kurumi.services.social_service import SocialService
from kurumi.ui.embeds import error_embed

logger = logging.getLogger("kurumi.bot")


def _safe_log(level: int, msg: str, *args: object, exc_info: Any = None) -> None:
    with contextlib.suppress(Exception):
        logger.log(level, msg, *args, exc_info=exc_info)


async def handle_app_command_error(
    interaction: discord.Interaction,
    error: app_commands.AppCommandError,
) -> None:
    """Fail-safe global error handler for all Kurumi slash commands."""
    command_name = (
        interaction.command.qualified_name
        if interaction.command is not None
        else "desconhecido"
    )
    guild_id = interaction.guild_id
    user_id = interaction.user.id if interaction.user is not None else None

    if isinstance(error, app_commands.MissingPermissions):
        user_message = "você não tem permissão para usar este comando."
        _safe_log(logging.WARNING, "/%s negado (MissingPermissions) | guild=%s user=%s", command_name, guild_id, user_id)
    elif isinstance(error, app_commands.BotMissingPermissions):
        user_message = "não tenho as permissões necessárias no servidor para executar este comando."
        _safe_log(logging.WARNING, "/%s falhou (BotMissingPermissions) | guild=%s user=%s", command_name, guild_id, user_id)
    elif isinstance(error, (app_commands.MissingRole, app_commands.MissingAnyRole)):
        user_message = "você não possui o cargo necessário para usar este comando."
        _safe_log(logging.WARNING, "/%s negado (MissingRole) | guild=%s user=%s", command_name, guild_id, user_id)
    elif isinstance(error, app_commands.NoPrivateMessage):
        user_message = "este comando só pode ser usado dentro de um servidor."
        _safe_log(logging.WARNING, "/%s bloqueado em DM | user=%s", command_name, user_id)
    elif isinstance(error, app_commands.CommandOnCooldown):
        retry = max(0.1, float(error.retry_after))
        user_message = f"aguarde `{retry:.1f}s` antes de usar este comando novamente."
        _safe_log(logging.WARNING, "/%s em cooldown (%.1fs) | guild=%s user=%s", command_name, retry, guild_id, user_id)
    elif isinstance(error, app_commands.CheckFailure):
        user_message = "você não tem permissão para usar este comando."
        _safe_log(logging.WARNING, "/%s negado (CheckFailure) | guild=%s user=%s", command_name, guild_id, user_id)
    elif isinstance(error, app_commands.TransformerError):
        user_message = "um dos parâmetros informados é inválido. verifique os valores e tente novamente."
        _safe_log(logging.WARNING, "/%s com parâmetro inválido | guild=%s user=%s", command_name, guild_id, user_id)
    elif isinstance(error, app_commands.CommandNotFound):
        user_message = "este comando não está disponível no momento."
        _safe_log(logging.WARNING, "CommandNotFound: %s | guild=%s user=%s", error.name, guild_id, user_id)
    else:
        original = error.original if isinstance(error, app_commands.CommandInvokeError) else error
        if isinstance(original, KurumiError):
            user_message = original.user_message
            _safe_log(logging.WARNING, "/%s erro de domínio: %s | guild=%s user=%s", command_name, original.log_message, guild_id, user_id)
        elif isinstance(original, discord.Forbidden):
            user_message = "não tenho permissão suficiente para concluir esta ação."
            _safe_log(logging.WARNING, "/%s falhou com discord.Forbidden | guild=%s user=%s", command_name, guild_id, user_id)
        else:
            user_message = "ocorreu um erro interno ao executar este comando. tente novamente mais tarde."
            _safe_log(
                logging.ERROR,
                "Erro inesperado em /%s | guild=%s user=%s",
                command_name,
                guild_id,
                user_id,
                exc_info=(type(original), original, original.__traceback__),
            )

    embed = error_embed(user_message)
    try:
        if interaction.response.is_done():
            await interaction.followup.send(embed=embed, ephemeral=True)
        else:
            await interaction.response.send_message(embed=embed, ephemeral=True)
    except Exception:
        _safe_log(logging.WARNING, "Falha ao responder erro de /%s | guild=%s user=%s", command_name, guild_id, user_id)


class KurumiBot(commands.Bot):
    """Main Kurumi Discord bot managing DB lifecycle, migrations, reliable EventBus, and Cogs."""

    def __init__(self, settings: Settings) -> None:
        intents = discord.Intents.default()
        intents.members = True
        intents.message_content = True

        super().__init__(command_prefix="k!", intents=intents)
        self.settings = settings
        self.db: DatabaseProtocol = (
            PostgresDatabase(settings.database_url)
            if settings.database_url
            else Database(settings.db_path)
        )
        self.migrator = Migrator(self.db)
        self.catalogs = CatalogRegistry.load()
        self.guild_repo = GuildSettingsRepository(self.db)
        self.event_repo = EventOutboxRepository(self.db)
        self.user_repo = UserRepository(self.db)
        self.economy_repo = EconomyRepository(self.db)
        self.social_repo = SocialRepository(self.db)
        self.community_repo = CommunityRepository(self.db)
        self.activity_repo = ActivityRepository(self.db)
        self.pet_repo = PetRepository(self.db)
        self.game_repo = GameRepository(self.db)
        self.event_bus = ReliableEventBus(self.db, self.event_repo)
        self.locks = LockManager()

        self.leveling_service = LevelingService(
            self.db, self.user_repo, self.economy_repo, self.event_bus, self.locks
        )
        self.economy_service = EconomyService(
            self.db, self.user_repo, self.economy_repo, self.event_bus, self.locks
        )
        self.shop_service = ShopService(
            self.db,
            self.user_repo,
            self.economy_repo,
            self.catalogs,
            self.event_bus,
            self.locks,
        )
        self.social_service = SocialService(
            self.db, self.social_repo, self.event_bus, self.locks
        )
        self.community_service = CommunityService(
            self.db, self.community_repo, self.economy_repo, self.event_bus
        )
        self.activity_service = ActivityService(
            self.db,
            self.user_repo,
            self.economy_repo,
            self.activity_repo,
            self.catalogs,
            self.event_bus,
            self.locks,
        )
        self.pet_service = PetService(
            self.db,
            self.pet_repo,
            self.economy_repo,
            self.catalogs,
            self.event_bus,
            self.locks,
        )
        self.game_service = GameService(
            self.db,
            self.game_repo,
            self.economy_repo,
            self.catalogs,
            self.event_bus,
            self.locks,
        )
        self.quest_service = QuestService(
            self.db,
            self.activity_repo,
            self.economy_repo,
            self.leveling_service,
            self.catalogs,
            self.event_bus,
        )
        self.achievement_service = AchievementService(
            self.db, self.user_repo, self.economy_repo, self.catalogs, self.event_bus
        )
        self.achievement_service.register_handlers()
        self.quest_service.register_handlers()

        self.tree.on_error = handle_app_command_error

    @tasks.loop(seconds=5.0)
    async def _outbox_dispatcher(self) -> None:
        try:
            await self.event_bus.dispatch_due_outbox(limit=50)
        except Exception:
            logger.exception("Unhandled error in outbox dispatcher loop.")

    @_outbox_dispatcher.before_loop
    async def _before_outbox_dispatcher(self) -> None:
        await self.wait_until_ready()

    async def setup_hook(self) -> None:
        await self.db.connect()
        applied = await self.migrator.apply_pending()
        logger.info("Database connected. Applied migrations: %s", applied)

        cogs_dir = Path(__file__).resolve().parent.parent / "cogs"
        if cogs_dir.exists():
            for file in sorted(cogs_dir.glob("*.py")):
                if file.name.startswith("_"):
                    continue
                extension = f"kurumi.cogs.{file.stem}"
                try:
                    await self.load_extension(extension)
                    logger.info("Loaded cog: %s", extension)
                except Exception:
                    logger.exception("Failed to load cog: %s", extension)

        from kurumi.cogs.community import (
            GiveawayJoinButton,
            PollVoteButton,
            SuggestionActionButton,
        )
        from kurumi.cogs.social import MarriageProposalButton

        self.add_dynamic_items(
            GiveawayJoinButton,
            SuggestionActionButton,
            PollVoteButton,
            MarriageProposalButton,
        )
        logger.info("Registered persistent dynamic button items.")

        self._outbox_dispatcher.start()

        env_override = {
            "SYNC_COMMANDS_ON_STARTUP": self.settings.sync_commands_on_startup,
            "PRIMARY_GUILD_ID": (
                str(self.settings.primary_guild_id)
                if self.settings.primary_guild_id is not None
                else ""
            ),
        }
        await sync_command_tree(self.tree, env_override)

    async def on_ready(self) -> None:
        if self.user:
            logger.info("Kurumi connected as %s (ID: %s)", self.user, self.user.id)

    async def close(self) -> None:
        if self._outbox_dispatcher.is_running():
            self._outbox_dispatcher.cancel()
        await self.db.close()
        await super().close()
