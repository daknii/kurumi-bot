from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

CARD_WIDTH = 900
CARD_HEIGHT = 470
BANNER_HEIGHT = 140
AVATAR_SIZE = 124
CARD_RADIUS = 24

BG_COLOR = (22, 19, 24, 255)
SURFACE_COLOR = (28, 24, 31, 185)
BORDER_COLOR = (255, 255, 255, 34)
TEXT_PRIMARY = (244, 242, 246, 255)
TEXT_SECONDARY = (210, 206, 218, 255)
TEXT_MUTED = (162, 156, 174, 255)

FONTS_DIR = Path(__file__).resolve().parent.parent.parent.parent / "assets" / "fonts"

REGULAR_FONT_CANDIDATES = [
    FONTS_DIR / "Inter-Regular.ttf",
    Path("C:/Windows/Fonts/segoeui.ttf"),
    Path("C:/Windows/Fonts/arial.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
]

BOLD_FONT_CANDIDATES = [
    FONTS_DIR / "Inter-Bold.ttf",
    Path("C:/Windows/Fonts/segoeuib.ttf"),
    Path("C:/Windows/Fonts/arialbd.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
]


@dataclass(slots=True)
class KurumiProfileCardData:
    display_name: str
    username: str
    title: str
    bio: str
    accent_hex: str
    level: int
    xp: int
    xp_next: int
    rank_pos: int | None
    wallet_coins: int
    bank_coins: int
    daily_streak: int
    active_pet_label: str = ""
    achievements: list[str] = field(default_factory=list)
    avatar_bytes: bytes | None = None
    banner_bytes: bytes | None = None


def _hex_to_rgb(hex_color: str, fallback: tuple[int, int, int] = (214, 69, 80)) -> tuple[int, int, int]:
    cleaned = hex_color.strip().lstrip("#")
    if len(cleaned) != 6:
        return fallback
    try:
        return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))
    except ValueError:
        return fallback


def _blend(c1: tuple[int, int, int], c2: tuple[int, int, int], alpha: float) -> tuple[int, int, int, int]:
    return (
        int(c1[0] * (1 - alpha) + c2[0] * alpha),
        int(c1[1] * (1 - alpha) + c2[1] * alpha),
        int(c1[2] * (1 - alpha) + c2[2] * alpha),
        255,
    )


def _load_font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in BOLD_FONT_CANDIDATES if bold else REGULAR_FONT_CANDIDATES:
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _text_width(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont) -> float:
    bbox = draw.textbbox((0, 0), text, font=font)
    return float(bbox[2] - bbox[0])


def _truncate(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont, max_w: float) -> str:
    if _text_width(draw, text, font) <= max_w:
        return text
    trimmed = text
    while trimmed and _text_width(draw, trimmed + "...", font) > max_w:
        trimmed = trimmed[:-1]
    return (trimmed.rstrip() + "...") if trimmed else "..."


def _prepare_banner(banner_bytes: bytes | None, accent_rgb: tuple[int, int, int]) -> Image.Image:
    if banner_bytes:
        try:
            with Image.open(io.BytesIO(banner_bytes)) as raw:
                fitted = ImageOps.fit(raw.convert("RGBA"), (CARD_WIDTH, CARD_HEIGHT), method=Image.Resampling.LANCZOS)
            overlay = Image.new("RGBA", (CARD_WIDTH, CARD_HEIGHT), (0, 0, 0, 0))
            ov_draw = ImageDraw.Draw(overlay)
            for y in range(CARD_HEIGHT):
                alpha = int(50 + (y / CARD_HEIGHT) * 150)
                ov_draw.line([(0, y), (CARD_WIDTH, y)], fill=(14, 12, 18, alpha))
            return Image.alpha_composite(fitted, overlay)
        except Exception:
            pass

    bg = Image.new("RGBA", (CARD_WIDTH, CARD_HEIGHT), BG_COLOR)
    draw = ImageDraw.Draw(bg)
    top_c = _blend((24, 20, 28), accent_rgb, 0.30)
    bot_c = (16, 14, 20, 255)
    for y in range(CARD_HEIGHT):
        t = y / max(CARD_HEIGHT - 1, 1)
        draw.line([(0, y), (CARD_WIDTH, y)], fill=_blend(top_c[:3], bot_c[:3], t))
    return bg


def _prepare_avatar(avatar_bytes: bytes | None, display_name: str, accent_rgb: tuple[int, int, int]) -> Image.Image:
    scale = 2
    size_hi = AVATAR_SIZE * scale
    ring_pad = 6 * scale
    outer_pad = 12 * scale
    total_hi = size_hi + outer_pad * 2

    canvas = Image.new("RGBA", (total_hi, total_hi), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    draw.ellipse((0, 0, total_hi - 1, total_hi - 1), fill=BG_COLOR)
    ring_start = outer_pad - ring_pad
    ring_end = total_hi - 1 - (outer_pad - ring_pad)
    draw.ellipse((ring_start, ring_start, ring_end, ring_end), fill=(*accent_rgb, 255))

    avatar_img: Image.Image | None = None
    if avatar_bytes:
        try:
            with Image.open(io.BytesIO(avatar_bytes)) as raw:
                avatar_img = ImageOps.fit(raw.convert("RGBA"), (size_hi, size_hi), method=Image.Resampling.LANCZOS)
        except Exception:
            avatar_img = None

    if avatar_img is None:
        avatar_img = Image.new("RGBA", (size_hi, size_hi), SURFACE_COLOR)
        fb = ImageDraw.Draw(avatar_img)
        initial = (display_name.strip()[:1] or "?").lower()
        fb_font = _load_font(84, bold=True)
        bbox = fb.textbbox((0, 0), initial, font=fb_font)
        fb.text(((size_hi - (bbox[2] - bbox[0])) / 2, (size_hi - (bbox[3] - bbox[1])) / 2), initial, font=fb_font, fill=TEXT_PRIMARY)

    mask = Image.new("L", (size_hi, size_hi), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size_hi - 1, size_hi - 1), fill=255)
    canvas.paste(avatar_img, (outer_pad, outer_pad), mask)
    return canvas.resize((AVATAR_SIZE + 12, AVATAR_SIZE + 12), Image.Resampling.LANCZOS)


def _round_corners(image: Image.Image, radius: int) -> Image.Image:
    scale = 2
    w, h = image.size
    mask_hi = Image.new("L", (w * scale, h * scale), 0)
    ImageDraw.Draw(mask_hi).rounded_rectangle((0, 0, w * scale - 1, h * scale - 1), radius=radius * scale, fill=255)
    mask = mask_hi.resize((w, h), Image.Resampling.LANCZOS)
    result = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    result.paste(image, (0, 0), mask)
    return result


def render_profile_card(data: KurumiProfileCardData) -> io.BytesIO:
    """Render Kurumi's 900x470 PNG profile card (lowercase aesthetic, ADR-0003)."""
    accent_rgb = _hex_to_rgb(data.accent_hex)
    accent_rgba = (*accent_rgb, 255)

    card = _prepare_banner(data.banner_bytes, accent_rgb)
    ui = Image.new("RGBA", (CARD_WIDTH, CARD_HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(ui)

    draw.rectangle((0, BANNER_HEIGHT - 2, CARD_WIDTH, BANNER_HEIGHT), fill=(*accent_rgb, 150))
    avatar = _prepare_avatar(data.avatar_bytes, data.display_name, accent_rgb)
    ui.alpha_composite(avatar, (36, 70))

    font_name = _load_font(28, bold=True)
    font_user = _load_font(15, bold=False)
    font_pill = _load_font(13, bold=True)
    font_label = _load_font(11, bold=True)
    font_value = _load_font(16, bold=True)
    font_bio = _load_font(14, bold=False)
    font_badge = _load_font(13, bold=False)

    header_x = 192
    header_right = CARD_WIDTH - 36

    pill_text = (data.title.strip() or "membro").lower()
    pill_w = int(_text_width(draw, pill_text, font_pill) + 28)
    pill_x = header_right - pill_w
    draw.rounded_rectangle((pill_x, 152, pill_x + pill_w, 180), radius=14, fill=_blend(SURFACE_COLOR[:3], accent_rgb, 0.25), outline=(*accent_rgb, 200), width=1)
    draw.text((pill_x + 14, 158), pill_text, font=font_pill, fill=TEXT_PRIMARY)

    name_text = _truncate(draw, data.display_name.lower(), font_name, max(140.0, pill_x - header_x - 16))
    draw.text((header_x, 148), name_text, font=font_name, fill=TEXT_PRIMARY)
    sub = f"@{data.username.lower()}"
    if data.active_pet_label.strip():
        sub = f"{sub}  ·  pet: {data.active_pet_label.strip().lower()}"
    draw.text((header_x, 184), _truncate(draw, sub, font_user, header_right - header_x), font=font_user, fill=TEXT_MUTED)

    # 3 info boxes: carteira, banco, daily streak
    stats_y, stats_h, gap = 222, 54, 12
    box_w = (CARD_WIDTH - 72 - gap * 2) // 3
    stats_items = [
        ("carteira", f"{data.wallet_coins:,} moedas"),
        ("banco", f"{data.bank_coins:,} moedas"),
        ("sequência daily", f"{data.daily_streak} dia(s)"),
    ]
    for idx, (label, value) in enumerate(stats_items):
        bx = 36 + idx * (box_w + gap)
        draw.rounded_rectangle((bx, stats_y, bx + box_w, stats_y + stats_h), radius=12, fill=SURFACE_COLOR, outline=BORDER_COLOR, width=1)
        draw.text((bx + 14, stats_y + 9), label, font=font_label, fill=TEXT_MUTED)
        draw.text((bx + 14, stats_y + 26), _truncate(draw, value, font_value, box_w - 28), font=font_value, fill=TEXT_PRIMARY)

    # Bio box
    bio_y, bio_h = 288, 64
    draw.rounded_rectangle((36, bio_y, CARD_WIDTH - 36, bio_y + bio_h), radius=12, fill=SURFACE_COLOR, outline=BORDER_COLOR, width=1)
    draw.rounded_rectangle((44, bio_y + 10, 48, bio_y + bio_h - 10), radius=2, fill=accent_rgba)
    draw.text((58, bio_y + 8), "sobre mim", font=font_label, fill=TEXT_MUTED)
    bio_text = data.bio.strip().lower() or "nenhuma bio definida · use /editar-perfil para personalizar"
    draw.text((58, bio_y + 28), _truncate(draw, bio_text, font_bio, CARD_WIDTH - 110), font=font_bio, fill=TEXT_SECONDARY if data.bio.strip() else TEXT_MUTED)

    # XP progress bar
    xp_y, xp_h = 364, 44
    draw.rounded_rectangle((36, xp_y, CARD_WIDTH - 36, xp_y + xp_h), radius=12, fill=SURFACE_COLOR, outline=BORDER_COLOR, width=1)
    rank_suffix = f" · #{data.rank_pos}" if data.rank_pos is not None else ""
    draw.text((50, xp_y + 8), f"nível {data.level}{rank_suffix}", font=font_label, fill=TEXT_PRIMARY)
    right_xp = f"{data.xp} / {max(1, data.xp_next)} xp"
    draw.text((CARD_WIDTH - 50 - _text_width(draw, right_xp, font_label), xp_y + 8), right_xp, font=font_label, fill=TEXT_MUTED)
    bar_x1, bar_x2, bar_y1, bar_y2 = 50, CARD_WIDTH - 50, xp_y + 27, xp_y + 35
    draw.rounded_rectangle((bar_x1, bar_y1, bar_x2, bar_y2), radius=4, fill=(255, 255, 255, 24))
    fill_w = int((bar_x2 - bar_x1) * min(1.0, max(0.0, data.xp / max(1, data.xp_next))))
    if fill_w >= 6:
        draw.rounded_rectangle((bar_x1, bar_y1, bar_x1 + fill_w, bar_y2), radius=4, fill=accent_rgba)

    # Achievements footer
    badges_y, badge_h, cursor_x, max_x = 422, 28, 36, CARD_WIDTH - 36
    if not data.achievements:
        draw.text((cursor_x, badges_y + 6), "sem conquistas ainda", font=font_badge, fill=TEXT_MUTED)
    else:
        for ach_name in data.achievements[:5]:
            label = ach_name.strip().lower()
            bw = int(_text_width(draw, label, font_badge) + 24)
            if cursor_x + bw > max_x:
                break
            draw.rounded_rectangle((cursor_x, badges_y, cursor_x + bw, badges_y + badge_h), radius=10, fill=_blend(SURFACE_COLOR[:3], accent_rgb, 0.16), outline=BORDER_COLOR, width=1)
            draw.text((cursor_x + 12, badges_y + 6), label, font=font_badge, fill=TEXT_PRIMARY)
            cursor_x += bw + 8

    draw.rounded_rectangle((0, 0, CARD_WIDTH - 1, CARD_HEIGHT - 1), radius=CARD_RADIUS, outline=BORDER_COLOR, width=1)
    final_card = _round_corners(Image.alpha_composite(card, ui), CARD_RADIUS)
    buf = io.BytesIO()
    final_card.save(buf, format="PNG", optimize=True)
    buf.seek(0)
    return buf
