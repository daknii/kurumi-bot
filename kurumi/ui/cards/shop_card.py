from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw

from kurumi.ui.cards.common import (
    BORDER_COLOR,
    CRIMSON_RGB,
    GOLD_RGB,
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

SHOP_CARD_WIDTH = 900
SHOP_CARD_HEIGHT = 360
SHOP_CARD_RADIUS = 22


@dataclass(slots=True)
class ShopHighlight:
    category: str
    count: int
    min_price: int
    sample: str


@dataclass(slots=True)
class ShopCardData:
    total_items: int
    highlights: list[ShopHighlight] = field(default_factory=list)
    subtitle: str = "ferramentas, ovos, boosters e consumíveis"


def render_shop_card(
    data: ShopCardData,
    *,
    assets_dir: Path | None = None,
) -> io.BytesIO:
    """Render a 900x360 stylized storefront card for /loja."""
    art_path = find_asset("shop", "loja_banner", assets_dir=assets_dir)
    art = load_fitted_image(art_path, (SHOP_CARD_WIDTH, SHOP_CARD_HEIGHT))
    if art is None:
        base = build_gradient_backdrop(
            (SHOP_CARD_WIDTH, SHOP_CARD_HEIGHT),
            CRIMSON_RGB,
            accent_strength=0.35,
        )
    else:
        base = apply_vertical_scrim(
            art,
            top_alpha=105,
            mid_alpha=55,
            bottom_alpha=238,
            mid_ratio=0.36,
        )

    ui = Image.new("RGBA", (SHOP_CARD_WIDTH, SHOP_CARD_HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(ui)

    font_pill = load_font(13, bold=True)
    font_title = load_font(32, bold=True)
    font_sub = load_font(15, bold=False)
    font_cat = load_font(14, bold=True)
    font_label = load_font(12, bold=True)
    font_sample = load_font(12, bold=False)

    # Top pills
    draw_pill(
        draw,
        28,
        24,
        "❖ mercado da kurumi",
        font_pill,
        fill_rgba=blend((20, 15, 22), CRIMSON_RGB, 0.34, out_alpha=225),
        outline_rgba=(*CRIMSON_RGB, 210),
        height=28,
    )

    count_text = f"{data.total_items} itens à venda"
    cw = int(text_width(draw, count_text, font_pill) + 28)
    draw_pill(
        draw,
        SHOP_CARD_WIDTH - 28 - cw,
        24,
        count_text,
        font_pill,
        fill_rgba=(20, 17, 25, 215),
        outline_rgba=(*GOLD_RGB, 160),
        text_rgba=(*GOLD_RGB, 255),
        height=28,
    )

    # Storefront title with subtle drop shadow for crisp legibility
    subtitle_text = truncate_text(draw, data.subtitle.lower(), font_sub, SHOP_CARD_WIDTH - 60)
    draw.text((32, 136), "loja da kurumi", font=font_title, fill=(10, 8, 14, 210))
    draw.text((30, 134), "loja da kurumi", font=font_title, fill=TEXT_PRIMARY)
    draw.text((31, 177), subtitle_text, font=font_sub, fill=(10, 8, 14, 210))
    draw.text((30, 176), subtitle_text, font=font_sub, fill=TEXT_SECONDARY)

    # Bottom showcase cards (up to 3 categories)
    highlights = data.highlights[:3]
    if highlights:
        card_y, card_h, gap = 222, 110, 14
        card_w = (SHOP_CARD_WIDTH - 56 - gap * (len(highlights) - 1)) // len(highlights)
        accents = (GOLD_RGB, CRIMSON_RGB, (162, 128, 245))
        for idx, hl in enumerate(highlights):
            cx = 28 + idx * (card_w + gap)
            acc = accents[idx % len(accents)]
            draw.rounded_rectangle(
                (cx, card_y, cx + card_w, card_y + card_h),
                radius=14,
                fill=SURFACE_COLOR,
                outline=(*acc, 115),
                width=1,
            )
            draw.rounded_rectangle(
                (cx + 14, card_y + 12, cx + 44, card_y + 15),
                radius=2,
                fill=(*acc, 235),
            )
            draw.text(
                (cx + 14, card_y + 24),
                truncate_text(draw, hl.category.lower(), font_cat, card_w - 28),
                font=font_cat,
                fill=TEXT_PRIMARY,
            )
            meta = f"{hl.count} item(ns) · a partir de {hl.min_price:,}"
            draw.text(
                (cx + 14, card_y + 48),
                truncate_text(draw, meta, font_label, card_w - 28),
                font=font_label,
                fill=(*acc, 255),
            )
            draw.text(
                (cx + 14, card_y + 74),
                truncate_text(draw, hl.sample.lower(), font_sample, card_w - 28),
                font=font_sample,
                fill=TEXT_MUTED,
            )

    draw.rounded_rectangle(
        (0, 0, SHOP_CARD_WIDTH - 1, SHOP_CARD_HEIGHT - 1),
        radius=SHOP_CARD_RADIUS,
        outline=BORDER_COLOR,
        width=2,
    )

    final = round_corners(Image.alpha_composite(base, ui), SHOP_CARD_RADIUS)
    return encode_png(final)
