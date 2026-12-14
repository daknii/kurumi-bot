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
    SKY_RGB,
    SURFACE_COLOR,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    apply_vertical_scrim,
    blend,
    build_gradient_backdrop,
    draw_pill,
    encode_png,
    find_asset,
    load_fitted_image,
    load_font,
    round_corners,
    text_width,
    truncate_text,
)

ZONE_CARD_WIDTH = 900
ZONE_CARD_HEIGHT = 340
ZONE_CARD_RADIUS = 22

ACTIVITY_STYLE: dict[str, tuple[str, tuple[int, int, int]]] = {
    "mine": ("❖ mineração", CRIMSON_RGB),
    "fish": ("❖ pesca", SKY_RGB),
    "forage": ("❖ coleta", EMERALD_RGB),
}


@dataclass(slots=True)
class ZoneCardData:
    zone_id: str
    zone_name: str
    activity: str
    item_name: str
    quantity: int
    explorer_name: str


def render_zone_card(
    data: ZoneCardData,
    *,
    assets_dir: Path | None = None,
) -> io.BytesIO:
    """Render a 900x340 gathering card for /minerar, /pescar, and /coletar."""
    act_label, accent_rgb = ACTIVITY_STYLE.get(
        data.activity.strip().lower(),
        ("❖ exploração", CRIMSON_RGB),
    )

    art_path = find_asset("zones", data.zone_id, assets_dir=assets_dir)
    if art_path is None:
        art_path = find_asset("zones", data.zone_name, assets_dir=assets_dir)
    art = load_fitted_image(art_path, (ZONE_CARD_WIDTH, ZONE_CARD_HEIGHT))
    if art is None:
        base = build_gradient_backdrop(
            (ZONE_CARD_WIDTH, ZONE_CARD_HEIGHT),
            accent_rgb,
            accent_strength=0.36,
        )
    else:
        base = apply_vertical_scrim(
            art,
            top_alpha=70,
            mid_alpha=24,
            bottom_alpha=236,
            mid_ratio=0.45,
        )

    ui = Image.new("RGBA", (ZONE_CARD_WIDTH, ZONE_CARD_HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(ui)

    font_pill = load_font(13, bold=True)
    font_zone = load_font(28, bold=True)
    font_sub = load_font(14, bold=False)
    font_loot = load_font(18, bold=True)
    font_label = load_font(11, bold=True)

    # Top activity pill
    draw_pill(
        draw,
        28,
        24,
        act_label,
        font_pill,
        fill_rgba=blend((18, 15, 24), accent_rgb, 0.34, out_alpha=220),
        outline_rgba=(*accent_rgb, 210),
        height=28,
    )

    # Bottom glass loot panel
    px1, py1, px2, py2 = 24, 218, ZONE_CARD_WIDTH - 24, ZONE_CARD_HEIGHT - 22
    draw.rounded_rectangle(
        (px1, py1, px2, py2),
        radius=16,
        fill=SURFACE_COLOR,
        outline=(*accent_rgb, 110),
        width=1,
    )
    draw.rounded_rectangle(
        (px1 + 10, py1 + 14, px1 + 14, py2 - 14),
        radius=2,
        fill=(*accent_rgb, 235),
    )

    # Right loot highlight box
    loot_text = f"+{data.quantity}x {data.item_name.strip().lower()}"
    loot_w = max(210, min(360, int(text_width(draw, loot_text, font_loot) + 38)))
    lx1 = px2 - 18 - loot_w
    ly1, ly2 = py1 + 16, py2 - 16
    draw.rounded_rectangle(
        (lx1, ly1, px2 - 18, ly2),
        radius=12,
        fill=blend((20, 16, 26), GOLD_RGB, 0.16, out_alpha=225),
        outline=(*GOLD_RGB, 185),
        width=1,
    )
    draw.text((lx1 + 16, ly1 + 10), "recurso obtido", font=font_label, fill=(*GOLD_RGB, 255))
    draw.text(
        (lx1 + 16, ly1 + 30),
        truncate_text(draw, loot_text, font_loot, loot_w - 32),
        font=font_loot,
        fill=TEXT_PRIMARY,
    )

    # Left zone title & explorer subtitle
    tx = px1 + 28
    max_title_w = max(180.0, lx1 - tx - 20)
    zone_title = truncate_text(draw, data.zone_name.strip().lower(), font_zone, max_title_w)
    draw.text((tx, py1 + 18), zone_title, font=font_zone, fill=TEXT_PRIMARY)

    explorer_line = f"explorado por {data.explorer_name.strip().lower()}"
    draw.text(
        (tx, py1 + 58),
        truncate_text(draw, explorer_line, font_sub, max_title_w),
        font=font_sub,
        fill=TEXT_SECONDARY if data.explorer_name.strip() else TEXT_MUTED,
    )

    draw.rounded_rectangle(
        (0, 0, ZONE_CARD_WIDTH - 1, ZONE_CARD_HEIGHT - 1),
        radius=ZONE_CARD_RADIUS,
        outline=BORDER_COLOR,
        width=2,
    )

    final = round_corners(Image.alpha_composite(base, ui), ZONE_CARD_RADIUS)
    return encode_png(final)
