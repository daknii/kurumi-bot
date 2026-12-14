from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from PIL import Image

from kurumi.cogs.games import RAID_BOSS_CARD_FILENAME, RaidBossView
from kurumi.cogs.pets import PET_CARD_FILENAME, PetCareView, Pets
from kurumi.cogs.shop import SHOP_CARD_FILENAME, Shop
from kurumi.data.loader import ItemDef
from kurumi.services.game_service import RAID_BOSS_CATALOG
from kurumi.ui.cards import (
    PetCardData,
    RaidBossCardData,
    ShopCardData,
    ShopHighlight,
    ZoneCardData,
    render_pet_card,
    render_raid_boss_card,
    render_shop_card,
    render_zone_card,
)
from kurumi.ui.cards.common import find_asset, slugify_asset_name


def test_slugify_and_catalog_assets_exist() -> None:
    assert slugify_asset_name("dragão de névoa lunar") == "dragao_de_nevoa_lunar"
    assert slugify_asset_name("guardião das sombras") == "guardiao_das_sombras"

    for boss_name, _hp in RAID_BOSS_CATALOG:
        assert find_asset("bosses", boss_name) is not None, f"missing boss art: {boss_name}"

    for zone_id in ("mina_pedra", "caverna_carmesim", "lago_sereno", "mar_neblina", "bosque_lua"):
        assert find_asset("zones", zone_id) is not None, f"missing zone art: {zone_id}"

    assert find_asset("shop", "loja_banner") is not None


@pytest.mark.parametrize("status", ["active", "defeated", "escaped"])
def test_render_raid_boss_card_with_art_and_fallback(tmp_path: Path, status: str) -> None:
    data = RaidBossCardData(
        boss_name="dragão de névoa lunar",
        current_hp=0 if status == "defeated" else 220,
        max_hp=450,
        attackers_count=3,
        top_attackers=[("monarca dani", 140), ("kira", 60), ("kurumi", 30)],
        status=status,
        last_action="monarca dani atacou causando 34 de dano!",
    )
    for assets_dir in (None, tmp_path):
        buf = render_raid_boss_card(data, assets_dir=assets_dir)
        with Image.open(buf) as img:
            assert img.format == "PNG"
            assert img.size == (900, 440)


@pytest.mark.parametrize(
    ("species_id", "rarity"),
    [
        ("mochi_cat", "common"),
        ("sakura_fox", "uncommon"),
        ("frost_wolf", "rare"),
        ("crimson_kitsune", "epic"),
        ("kurumi_neko", "legendary"),
    ],
)
def test_render_pet_card_with_art_and_fallback(
    tmp_path: Path, species_id: str, rarity: str
) -> None:
    data = PetCardData(
        pet_id=42,
        species_id=species_id,
        species_name=species_id.replace("_", " "),
        display_name="companheiro",
        rarity=rarity,
        stars=4,
        level=10,
        max_level=30,
        xp=310,
        xp_next=600,
        status="idle",
        affection=90,
        hunger=75,
        energy=80,
        atk=22,
        defense=18,
        hunt=25,
        endurance=20,
        unspent_train_points=1,
    )
    for assets_dir in (None, tmp_path):
        buf = render_pet_card(data, assets_dir=assets_dir)
        with Image.open(buf) as img:
            assert img.format == "PNG"
            assert img.size == (900, 420)


def test_render_shop_card_with_art_and_fallback(tmp_path: Path) -> None:
    data = ShopCardData(
        total_items=12,
        highlights=[
            ShopHighlight("ferramentas", 4, 180, "picareta de madeira, vara simples"),
            ShopHighlight("ovos & pets", 3, 250, "ovo básico, ovo místico"),
            ShopHighlight("consumíveis", 5, 120, "poção de xp, amuleto"),
        ],
    )
    for assets_dir in (None, tmp_path):
        buf = render_shop_card(data, assets_dir=assets_dir)
        with Image.open(buf) as img:
            assert img.format == "PNG"
            assert img.size == (900, 360)


@pytest.mark.parametrize("activity", ["mine", "fish", "forage"])
def test_render_zone_card_with_art_and_fallback(tmp_path: Path, activity: str) -> None:
    data = ZoneCardData(
        zone_id="caverna_carmesim",
        zone_name="caverna carmesim",
        activity=activity,
        item_name="gema carmesim",
        quantity=2,
        explorer_name="monarca dani",
    )
    for assets_dir in (None, tmp_path):
        buf = render_zone_card(data, assets_dir=assets_dir)
        with Image.open(buf) as img:
            assert img.format == "PNG"
            assert img.size == (900, 340)


def _mock_interaction(user_id: int, display_name: str = "tester") -> MagicMock:
    inter = MagicMock()
    inter.user = SimpleNamespace(id=user_id, mention=f"<@{user_id}>", display_name=display_name)
    inter.guild = SimpleNamespace(id=1)
    inter.channel_id = 2
    inter.response = MagicMock()
    inter.response.defer = AsyncMock()
    inter.response.send_message = AsyncMock()
    inter.followup = MagicMock()
    inter.followup.send = AsyncMock()
    inter.edit_original_response = AsyncMock()
    return inter


async def test_raid_boss_throttle_and_final_blow_render() -> None:
    bot = MagicMock()
    bot.pet_repo = SimpleNamespace(get_active_pet=AsyncMock(return_value=None))
    bot.game_service = SimpleNamespace(
        settle_raid_boss=AsyncMock(return_value=SimpleNamespace(payouts=[]))
    )

    view = RaidBossView(
        bot,
        guild_id=1,
        channel_id=2,
        boss_name="dragão de névoa lunar",
        max_hp=500,
    )

    # First hit renders card immediately because _last_card_render_at starts at 0.0
    inter1 = _mock_interaction(101, "dani")
    await view.btn_attack.callback(inter1)
    kwargs1 = inter1.edit_original_response.await_args.kwargs
    assert "attachments" in kwargs1
    assert len(kwargs1["attachments"]) == 1
    assert kwargs1["attachments"][0].filename == RAID_BOSS_CARD_FILENAME
    assert kwargs1["embed"].image.url == f"attachment://{RAID_BOSS_CARD_FILENAME}"

    # Rapid second hit from another user within 2s skips PNG upload (anti-spam throttle)
    view._last_card_render_at = time.monotonic()
    inter2 = _mock_interaction(102, "kira")
    await view.btn_attack.callback(inter2)
    kwargs2 = inter2.edit_original_response.await_args.kwargs
    assert "attachments" not in kwargs2
    assert kwargs2["embed"].image.url == f"attachment://{RAID_BOSS_CARD_FILENAME}"

    # Final blow ALWAYS renders final defeated card even inside throttle window
    view.current_hp = 5
    view._last_card_render_at = time.monotonic()
    inter3 = _mock_interaction(103, "kurumi")
    await view.btn_attack.callback(inter3)
    kwargs3 = inter3.edit_original_response.await_args.kwargs
    assert view.settled is True
    assert "attachments" in kwargs3
    assert kwargs3["attachments"][0].filename == RAID_BOSS_CARD_FILENAME


async def test_shop_and_pet_commands_attach_visual_cards() -> None:
    bot = MagicMock()
    items = [
        ItemDef(
            item_id="picareta_madeira",
            name="picareta de madeira",
            description="minera pedra",
            category="tool",
            price=200,
            in_shop=True,
            usable=False,
            effect="none",
            effect_value=None,
        ),
        ItemDef(
            item_id="ovo_basico",
            name="ovo básico",
            description="choca pet",
            category="consumable",
            price=500,
            in_shop=True,
            usable=False,
            effect="none",
            effect_value=None,
        ),
    ]
    bot.shop_service = SimpleNamespace(list_items=lambda: items)

    shop_cog = Shop(bot)
    inter_shop = _mock_interaction(201, "dani")
    await cast(Any, shop_cog.loja.callback)(shop_cog, inter_shop)
    inter_shop.response.defer.assert_awaited_once()
    shop_kwargs = inter_shop.followup.send.await_args.kwargs
    assert isinstance(shop_kwargs["file"], discord.File)
    assert shop_kwargs["file"].filename == SHOP_CARD_FILENAME
    assert shop_kwargs["embed"].image.url == f"attachment://{SHOP_CARD_FILENAME}"

    # Pet /pet ver and live care update
    pet_rec = SimpleNamespace(
        id=1,
        species_id="sakura_fox",
        nickname="kitsunezinha",
        rarity="uncommon",
        stars=2,
        level=4,
        max_level=30,
        xp=100,
        status="idle",
        affection=80,
        hunger=70,
        energy=90,
        total_atk=12,
        total_def=10,
        total_hunt=14,
        total_end=11,
        unspent_train_points=0,
    )
    bot.catalogs = SimpleNamespace(pets={"sakura_fox": SimpleNamespace(name="raposa sakura")})
    bot.pet_repo = SimpleNamespace(get_active_pet=AsyncMock(return_value=pet_rec))
    bot.pet_service = SimpleNamespace(
        species_display=lambda _p: "🦊 kitsunezinha",
        care_pet=AsyncMock(return_value=SimpleNamespace(pet=pet_rec)),
    )

    pets_cog = Pets(bot)
    inter_pet = _mock_interaction(202, "dani")
    await cast(Any, pets_cog.pet_ver.callback)(pets_cog, inter_pet)
    pet_kwargs = inter_pet.followup.send.await_args.kwargs
    assert isinstance(pet_kwargs["file"], discord.File)
    assert pet_kwargs["file"].filename == PET_CARD_FILENAME
    assert pet_kwargs["embed"].image.url == f"attachment://{PET_CARD_FILENAME}"

    care_view = PetCareView(bot, owner_id=202)
    inter_care = _mock_interaction(202, "dani")
    await care_view.feed_btn.callback(inter_care)
    care_kwargs = inter_care.edit_original_response.await_args.kwargs
    assert len(care_kwargs["attachments"]) == 1
    assert care_kwargs["attachments"][0].filename == PET_CARD_FILENAME
