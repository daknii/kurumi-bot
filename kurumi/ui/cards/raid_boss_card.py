from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw

from kurumi.ui.cards.common import (
    AMBER_RGB,
    BORDER_COLOR,
    CRIMSON_RGB,
    EMERALD_RGB,
    GOLD_RGB,
    SURFACE_COLOR,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    apply_vertical_scrim,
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

BOSS_CARD_WIDTH = 900
BOSS_CARD_HEIGHT = 440
BOSS_CARD_RADIUS = 22


@dataclass(slots=True)
class RaidBossCardData:
    boss_name: str
    current_hp: int
    max_hp: int
    attackers_count: int
    top_attackers: list[tuple[str, int]] = field(default_factory=list)
    status: str = "active"  # "active" | "defeated" | "escaped"
    last_action: str = ""


def _status_style(status: str) -> tuple[str, tuple[int, int, int]]:
    if status == "defeated":
        return ("❖ raid boss · derrotado", EMERALD_RGB)
    if status == "escaped":
        return ("❖ raid boss · escapou", AMBER_RGB)
    return ("❖ raid boss cooperativo", CRIMSON_RGB)


def render_raid_boss_card(
    data: RaidBossCardData,
    *,
    assets_dir: Path | None = None,
) -> io.BytesIO:
    """Render a 900x440 anime Raid Boss card with live HP bar and top damage strip."""
    status_label, accent_rgb = _status_style(data.status)

    art_path = find_asset("bosses", data.boss_name, assets_dir=assets_dir)
    art = load_fitted_image(art_path, (BOSS_CARD_WIDTH, BOSS_CARD_HEIGHT))
    if art is None:
        base = build_gradient_backdrop(
            (BOSS_CARD_WIDTH, BOSS_CARD_HEIGHT),
            accent_rgb,
            accent_strength=0.38,
        )
    else:
        base = apply_vertical_scrim(
            art,
            top_alpha=88,
            mid_alpha=32,
            bottom_alpha=240,
            mid_ratio=0.40,
        )

    ui = Image.new("RGBA", (BOSS_CARD_WIDTH, BOSS_CARD_HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(ui)

    font_pill = load_font(13, bold=True)
    font_title = load_font(28, bold=True)
    font_hp = load_font(16, bold=True)
    font_label = load_font(12, bold=True)
    font_sub = load_font(14, bold=False)

    # Top status badge (left) and attackers badge (right)
    draw_pill(
        draw,
        28,
        24,
        status_label,
        font_pill,
        fill_rgba=blend((18, 14, 22), accent_rgb, 0.34, out_alpha=225),
        outline_rgba=(*accent_rgb, 210),
        height=30,
    )

    attackers_text = f"{data.attackers_count} atacante(s)"
    att_w = int(text_width(draw, attackers_text, font_pill) + 28)
    draw_pill(
        draw,
        BOSS_CARD_WIDTH - 28 - att_w,
        24,
        attackers_text,
        font_pill,
        fill_rgba=(20, 17, 25, 215),
        outline_rgba=BORDER_COLOR,
        text_rgba=TEXT_SECONDARY,
        height=30,
    )

    # Bottom frosted glass HUD panel
    panel_x1, panel_x2 = 24, BOSS_CARD_WIDTH - 24
    panel_y1, panel_y2 = 258, BOSS_CARD_HEIGHT - 22
    draw.rounded_rectangle(
        (panel_x1, panel_y1, panel_x2, panel_y2),
        radius=16,
        fill=SURFACE_COLOR,
        outline=(*accent_rgb, 110),
        width=1,
    )
    # Accent left ribbon
    draw.rounded_rectangle(
        (panel_x1 + 10, panel_y1 + 14, panel_x1 + 14, panel_y2 - 14),
        radius=2,
        fill=(*accent_rgb, 235),
    )

    inner_x = panel_x1 + 28
    inner_right = panel_x2 - 24

    # Boss name + HP numeric readout
    safe_max = max(1, data.max_hp)
    safe_cur = max(0, min(safe_max, data.current_hp))
    hp_ratio = safe_cur / safe_max
    hp_pct = int(round(hp_ratio * 100))

    hp_text = f"{safe_cur:,} / {safe_max:,} hp ({hp_pct}%)"
    hp_w = text_width(draw, hp_text, font_hp)
    boss_title = truncate_text(
        draw,
        data.boss_name.strip().lower() or "chefe misterioso",
        font_title,
        max(200.0, (inner_right - inner_x) - hp_w - 20),
    )
    draw.text((inner_x, panel_y1 + 14), boss_title, font=font_title, fill=TEXT_PRIMARY)
    draw.text(
        (inner_right - hp_w, panel_y1 + 22),
        hp_text,
        font=font_hp,
        fill=(*GOLD_RGB, 255) if data.status == "active" else (*accent_rgb, 255),
    )

    # Vivid HP progress bar
    bar_rgb: tuple[int, int, int]
    if data.status == "defeated" or hp_ratio <= 0:
        bar_rgb = EMERALD_RGB
    elif hp_ratio <= 0.25:
        bar_rgb = GOLD_RGB
    else:
        bar_rgb = CRIMSON_RGB

    bar_y1 = panel_y1 + 56
    bar_y2 = bar_y1 + 16
    draw_progress_bar(
        draw,
        (inner_x, bar_y1, inner_right, bar_y2),
        hp_ratio,
        (bar_rgb[0], bar_rgb[1], bar_rgb[2], 255),
        track_rgba=(255, 255, 255, 32),
        radius=8,
    )

    # Top damage strip (up to 3 pills)
    strip_y = bar_y2 + 16
    top_entries = data.top_attackers[:3]
    if top_entries:
        slot_gap = 10
        slot_w = (inner_right - inner_x - slot_gap * 2) // 3
        for idx, (label, dmg) in enumerate(top_entries):
            sx = inner_x + idx * (slot_w + slot_gap)
            medal_rgb = GOLD_RGB if idx == 0 else (CRIMSON_RGB if idx == 1 else (168, 162, 182))
            draw.rounded_rectangle(
                (sx, strip_y, sx + slot_w, strip_y + 34),
                radius=10,
                fill=(18, 15, 22, 200),
                outline=(*medal_rgb, 110),
                width=1,
            )
            rank_txt = f"#{idx + 1}"
            draw.text((sx + 10, strip_y + 9), rank_txt, font=font_label, fill=(*medal_rgb, 255))
            dmg_txt = f"{dmg:,} dano"
            dmg_w = text_width(draw, dmg_txt, font_label)
            name_max = max(50.0, slot_w - dmg_w - 46)
            short_name = truncate_text(draw, label.strip().lower(), font_sub, name_max)
            draw.text((sx + 34, strip_y + 8), short_name, font=font_sub, fill=TEXT_PRIMARY)
            draw.text((sx + slot_w - 10 - dmg_w, strip_y + 9), dmg_txt, font=font_label, fill=TEXT_SECONDARY)
    else:
        draw.text(
            (inner_x, strip_y + 6),
            "nenhum ataque registrado · clique em atacar para iniciar a batalha",
            font=font_sub,
            fill=TEXT_MUTED,
        )

    # Subtle action / footer line inside panel
    footer_line = data.last_action.strip().lower()
    if not footer_line:
        if data.status == "defeated":
            footer_line = "vitória da comunidade · recompensas distribuídas"
        elif data.status == "escaped":
            footer_line = "tempo esgotado · o chefe desapareceu na neblina"
        else:
            footer_line = "todos que atacarem dividem as moedas e drops raros"
    draw.text(
        (inner_x, panel_y2 - 26),
        truncate_text(draw, footer_line, font_label, inner_right - inner_x),
        font=font_label,
        fill=TEXT_MUTED,
    )

    # Outer border
    draw.rounded_rectangle(
        (0, 0, BOSS_CARD_WIDTH - 1, BOSS_CARD_HEIGHT - 1),
        radius=BOSS_CARD_RADIUS,
        outline=(*accent_rgb, 130),
        width=2,
    )

    final = round_corners(Image.alpha_composite(base, ui), BOSS_CARD_RADIUS)
    return encode_png(final)
