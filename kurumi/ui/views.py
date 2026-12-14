from __future__ import annotations

import contextlib
import logging

import discord

from kurumi.core.errors import KurumiError
from kurumi.ui.embeds import error_embed

logger = logging.getLogger("kurumi.ui.views")


async def handle_interaction_error(
    interaction: discord.Interaction,
    error: Exception,
    source_name: str,
) -> None:
    """Fail-safe error handler shared by SafeView, SafeModal, and DynamicItem callbacks."""
    if isinstance(error, KurumiError):
        msg = error.user_message
        logger.warning("%s domain error: %s", source_name, error.log_message)
    else:
        msg = "ocorreu um erro interno ao processar esta interação."
        logger.exception("Unhandled error in %s", source_name)

    embed = error_embed(msg)
    try:
        if interaction.response.is_done():
            await interaction.followup.send(embed=embed, ephemeral=True)
        else:
            await interaction.response.send_message(embed=embed, ephemeral=True)
    except Exception:
        pass


class SafeView(discord.ui.View):
    """Base View with fail-safe error handling and automatic button disabling on timeout."""

    def __init__(self, *, timeout: float | None = 180.0) -> None:
        super().__init__(timeout=timeout)
        self.message: discord.Message | None = None

    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
        item: discord.ui.Item[discord.ui.View],
    ) -> None:
        await handle_interaction_error(
            interaction,
            error,
            f"View {type(self).__name__} (item={item})",
        )

    async def on_timeout(self) -> None:
        changed = False
        for child in self.children:
            if isinstance(child, (discord.ui.Button, discord.ui.Select)) and not child.disabled:
                child.disabled = True
                changed = True
        if changed and self.message is not None:
            with contextlib.suppress(discord.HTTPException):
                await self.message.edit(view=self)


class SafeModal(discord.ui.Modal):
    """Base Modal with fail-safe error handling for on_submit callbacks."""

    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
    ) -> None:
        await handle_interaction_error(
            interaction,
            error,
            f"Modal {type(self).__name__}",
        )


class ConfirmView(SafeView):
    """Reusable two-button confirmation dialog locked to the invoking user."""

    def __init__(self, *, author_id: int, timeout: float = 60.0) -> None:
        super().__init__(timeout=timeout)
        self.author_id = author_id
        self.confirmed: bool | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=error_embed("apenas quem iniciou esta ação pode responder."),
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="confirmar", style=discord.ButtonStyle.success)
    async def confirm(
        self,
        interaction: discord.Interaction,
        _button: discord.ui.Button[ConfirmView],
    ) -> None:
        self.confirmed = True
        self.stop()
        await interaction.response.defer()

    @discord.ui.button(label="cancelar", style=discord.ButtonStyle.secondary)
    async def cancel(
        self,
        interaction: discord.Interaction,
        _button: discord.ui.Button[ConfirmView],
    ) -> None:
        self.confirmed = False
        self.stop()
        await interaction.response.defer()


class PaginatorView(SafeView):
    """Reusable embed paginator locked to an optional author_id."""

    def __init__(
        self,
        pages: list[discord.Embed],
        *,
        author_id: int | None = None,
        timeout: float = 120.0,
    ) -> None:
        super().__init__(timeout=timeout)
        if not pages:
            raise ValueError("PaginatorView requires at least one page.")
        self.pages = pages
        self.author_id = author_id
        self.index = 0
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        self.prev_button.disabled = self.index <= 0
        self.next_button.disabled = self.index >= len(self.pages) - 1

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if self.author_id is not None and interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=error_embed("apenas quem abriu este menu pode navegar."),
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="◀", style=discord.ButtonStyle.secondary)
    async def prev_button(
        self,
        interaction: discord.Interaction,
        _button: discord.ui.Button[PaginatorView],
    ) -> None:
        self.index = max(0, self.index - 1)
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.pages[self.index], view=self)

    @discord.ui.button(label="▶", style=discord.ButtonStyle.secondary)
    async def next_button(
        self,
        interaction: discord.Interaction,
        _button: discord.ui.Button[PaginatorView],
    ) -> None:
        self.index = min(len(self.pages) - 1, self.index + 1)
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.pages[self.index], view=self)
