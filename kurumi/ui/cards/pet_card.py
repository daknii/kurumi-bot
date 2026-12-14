from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw

from kurumi.ui.cards.common import (
    BORDER_COLOR,
    CRIMSON_RGB,
    EMERALD_RGB,
    GOLD_RGB,
    RARITY_COLORS,
    RARITY_LABELS_PT,
    SKY_RGB,
    SURFACE_COLOR,
    SURFACE_SOFT,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    blend,
    build_gradient_backdrop,
    draw_pill,
    draw_progress_bar,
    encode_png,
    find_asset,
    load_fitted_image,
    load_font,
    round_corners,
    text_width,
    truncate_text,
)

PET_CARD_WIDTH = 900
PET_CARD_HEIGHT = 420
PET_CARD_RADIUS = 22
PORTRAIT_SIZE = 328


@dataclass(slots=True)
class PetCardData:
    pet_id: int
    species_id: str
    species_name: str
    display_name: str
    rarity: str
    stars: int
    level: int
    max_level: int
    xp: int
    xp_next: int
    status: str
    affection: int
    hunger: int
    energy: int
    atk: int
    defense: int
    hunt: int
    endurance: int
    unspent_train_points: int = 0


def _build_portrait(
    data: PetCardData,
    rarity_rgb: tuple[int, int, int],
    *,
    assets_dir: Path | None = None,
) -> Image.Image:
    art_path = find_asset("pets", data.species_id, assets_dir=assets_dir)
    art = load_fitted_image(art_path, (PORTRAIT_SIZE, PORTRAIT_SIZE))
    if art is None:
        # Elegant mystical fallback portrait matching rarity palette
        art = build_gradient_backdrop(
            (PORTRAIT_SIZE, PORTRAIT_SIZE),
            rarity_rgb,
            accent_strength=0.42,
        )
        draw = ImageDraw.Draw(art)
        font_emblem = load_font(68, bold=True)
        font_cap = load_font(14, bold=True)
        emblem = "❖"
        ew = text_width(draw, emblem, font_emblem)
        draw.text(
            ((PORTRAIT_SIZE - ew) / 2, PORTRAIT_SIZE * 0.30),
            emblem,
            font=font_emblem,
            fill=(*rarity_rgb, 230),
        )
        sp_label = truncate_text(draw, data.species_name.lower(), font_cap, PORTRAIT_SIZE - 40)
        sw = text_width(draw, sp_label, font_cap)
        draw.text(
            ((PORTRAIT_SIZE - sw) / 2, PORTRAIT_SIZE * 0.68),
            sp_label,
            font=font_cap,
            fill=TEXT_SECONDARY,
        )

    rounded = round_corners(art, 18)
    framed = Image.new("RGBA", (PORTRAIT_SIZE, PORTRAIT_SIZE), (0, 0, 0, 0))
    framed.alpha_composite(rounded)
    fdraw = ImageDraw.Draw(framed)
    fdraw.rounded_rectangle(
        (0, 0, PORTRAIT_SIZE - 1, PORTRAIT_SIZE - 1),
        radius=18,
        outline=(*rarity_rgb, 210),
        width=2,
    )
    return framed


def render_pet_card(
    data: PetCardData,
    *,
    assets_dir: Path | None = None,
) -> io.BytesIO:
    """Render a 900x420 dynamic Pillow card for /pet ver."""
    rarity_key = data.rarity.strip().lower()
    rarity_rgb = RARITY_COLORS.get(rarity_key, CRIMSON_RGB)
    rarity_label = RARITY_LABELS_PT.get(rarity_key, rarity_key or "comum")

    base = build_gradient_backdrop(
        (PET_CARD_WIDTH, PET_CARD_HEIGHT),
        rarity_rgb,
        accent_strength=0.22,
    )
    ui = Image.new("RGBA", (PET_CARD_WIDTH, PET_CARD_HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(ui)

    # Left portrait
    portrait = _build_portrait(data, rarity_rgb, assets_dir=assets_dir)
    portrait_x = 30
    portrait_y = (PET_CARD_HEIGHT - PORTRAIT_SIZE) // 2
    ui.alpha_composite(portrait, (portrait_x, portrait_y))

    # Right column layout
    rx = portrait_x + PORTRAIT_SIZE + 28
    r_right = PET_CARD_WIDTH - 30
    rw = r_right - rx

    font_name = load_font(27, bold=True)
    font_sub = load_font(14, bold=False)
    font_pill = load_font(12, bold=True)
    font_label = load_font(12, bold=True)
    font_stat_val = load_font(19, bold=True)
    font_stars = load_font(15, bold=True)

    # Top row: Rarity pill + stars
    pill_w = draw_pill(
        draw,
        rx,
        34,
        f"❖ {rarity_label}",
        font_pill,
        fill_rgba=blend((22, 18, 28), rarity_rgb, 0.30, out_alpha=230),
        outline_rgba=(*rarity_rgb, 210),
        height=26,
    )
    clamped_stars = max(0, min(5, data.stars))
    stars_str = "★" * clamped_stars + "☆" * (5 - clamped_stars)
    draw.text((rx + pill_w + 14, 38), stars_str, font=font_stars, fill=(*GOLD_RGB, 255))

    status_pill_txt = data.status.strip().lower() or "idle"
    spw = int(text_width(draw, status_pill_txt, font_pill) + 24)
    draw_pill(
        draw,
        r_right - spw,
        34,
        status_pill_txt,
        font_pill,
        fill_rgba=SURFACE_SOFT,
        outline_rgba=BORDER_COLOR,
        text_rgba=TEXT_SECONDARY,
        pad_x=12,
        height=26,
    )

    # Pet name + subtitle
    title_text = truncate_text(draw, data.display_name.strip().lower(), font_name, rw)
    draw.text((rx, 70), title_text, font=font_name, fill=TEXT_PRIMARY)

    sub_text = f"#{data.pet_id}  ·  {data.species_name.strip().lower()}"
    if data.unspent_train_points > 0:
        sub_text += f"  ·  +{data.unspent_train_points} pt(s) treino"
    draw.text((rx, 106), truncate_text(draw, sub_text, font_sub, rw), font=font_sub, fill=TEXT_MUTED)

    # XP bar panel
    xp_y, xp_h = 138, 52
    draw.rounded_rectangle(
        (rx, xp_y, r_right, xp_y + xp_h),
        radius=12,
        fill=SURFACE_COLOR,
        outline=BORDER_COLOR,
        width=1,
    )
    lvl_txt = f"nível {data.level} / {data.max_level}"
    xp_txt = f"{data.xp:,} / {max(1, data.xp_next):,} xp"
    draw.text((rx + 14, xp_y + 9), lvl_txt, font=font_label, fill=TEXT_PRIMARY)
    draw.text(
        (r_right - 14 - text_width(draw, xp_txt, font_label), xp_y + 9),
        xp_txt,
        font=font_label,
        fill=TEXT_MUTED,
    )
    draw_progress_bar(
        draw,
        (rx + 14, xp_y + 32, r_right - 14, xp_y + 41),
        data.xp / max(1, data.xp_next),
        (*rarity_rgb, 255),
        radius=5,
    )

    # Care meters (carinho, fome, energia)
    care_y, care_h = 204, 86
    draw.rounded_rectangle(
        (rx, care_y, r_right, care_y + care_h),
        radius=12,
        fill=SURFACE_COLOR,
        outline=BORDER_COLOR,
        width=1,
    )
    meters = [
        ("carinho", data.affection, CRIMSON_RGB),
        ("fome", data.hunger, GOLD_RGB),
        ("energia", data.energy, SKY_RGB),
    ]
    for idx, (label, val, m_rgb) in enumerate(meters):
        my = care_y + 12 + idx * 24
        draw.text((rx + 14, my), label, font=font_label, fill=TEXT_SECONDARY)
        val_clamped = max(0, min(100, val))
        pct_txt = f"{val_clamped}%"
        draw.text(
            (r_right - 14 - text_width(draw, pct_txt, font_label), my),
            pct_txt,
            font=font_label,
            fill=TEXT_PRIMARY,
        )
        draw_progress_bar(
            draw,
            (rx + 92, my + 3, r_right - 64, my + 12),
            val_clamped / 100.0,
            (*m_rgb, 255),
            radius=4,
        )

    # 4 Attribute tiles (ATK, DEF, CAÇA, RES)
    stat_y, stat_h, gap = 304, 70, 10
    tile_w = (rw - gap * 3) // 4
    stats = [
        ("atk", data.atk, CRIMSON_RGB),
        ("def", data.defense, SKY_RGB),
        ("caça", data.hunt, GOLD_RGB),
        ("res", data.endurance, EMERALD_RGB),
    ]
    for idx, (s_label, s_val, s_rgb) in enumerate(stats):
        tx = rx + idx * (tile_w + gap)
        draw.rounded_rectangle(
            (tx, stat_y, tx + tile_w, stat_y + stat_h),
            radius=12,
            fill=SURFACE_COLOR,
            outline=(*s_rgb, 95),
            width=1,
        )
        draw.rounded_rectangle(
            (tx + 12, stat_y + 9, tx + 36, stat_y + 12),
            radius=2,
            fill=(*s_rgb, 235),
        )
        draw.text((tx + 12, stat_y + 18), s_label, font=font_label, fill=TEXT_MUTED)
        draw.text((tx + 12, stat_y + 36), str(s_val), font=font_stat_val, fill=TEXT_PRIMARY)

    # Outer border
    draw.rounded_rectangle(
        (0, 0, PET_CARD_WIDTH - 1, PET_CARD_HEIGHT - 1),
        radius=PET_CARD_RADIUS,
        outline=(*rarity_rgb, 130),
        width=2,
    )

    final = round_corners(Image.alpha_composite(base, ui), PET_CARD_RADIUS)
    return encode_png(final)
