from __future__ import annotations

import io
import math
import re
import unicodedata
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

BG_COLOR = (22, 19, 24, 255)
SURFACE_COLOR = (24, 20, 28, 208)
SURFACE_SOFT = (28, 24, 33, 180)
BORDER_COLOR = (255, 255, 255, 38)
TEXT_PRIMARY = (246, 243, 248, 255)
TEXT_SECONDARY = (214, 209, 222, 255)
TEXT_MUTED = (166, 160, 178, 255)

CRIMSON_RGB = (214, 69, 80)
GOLD_RGB = (232, 184, 75)
EMERALD_RGB = (87, 242, 135)
AMBER_RGB = (245, 194, 73)
SKY_RGB = (96, 175, 245)

RARITY_COLORS: dict[str, tuple[int, int, int]] = {
    "common": (164, 172, 186),
    "uncommon": (98, 212, 146),
    "rare": (92, 168, 245),
    "epic": (184, 108, 245),
    "legendary": (235, 182, 66),
}

RARITY_LABELS_PT: dict[str, str] = {
    "common": "comum",
    "uncommon": "incomum",
    "rare": "raro",
    "epic": "épico",
    "legendary": "lendário",
}

ASSETS_DIR = Path(__file__).resolve().parent.parent.parent / "assets"
FONTS_DIR = Path(__file__).resolve().parent.parent.parent.parent / "assets" / "fonts"

ASSET_EXTENSIONS = (".png", ".webp", ".jpg", ".jpeg")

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

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def slugify_asset_name(value: str) -> str:
    """Normalize a display name or id to an ASCII snake_case asset stem."""
    normalized = unicodedata.normalize("NFKD", value.strip().lower())
    ascii_only = normalized.encode("ascii", "ignore").decode("ascii")
    return _NON_ALNUM_RE.sub("_", ascii_only).strip("_")


def find_asset(
    category: str,
    name: str,
    *,
    assets_dir: Path | None = None,
) -> Path | None:
    """Resolve an asset file under kurumi/assets/<category>/<slug>.<ext>."""
    slug = slugify_asset_name(name)
    if not slug:
        return None
    root = assets_dir if assets_dir is not None else ASSETS_DIR
    cat_dir = root / category
    for ext in ASSET_EXTENSIONS:
        candidate = cat_dir / f"{slug}{ext}"
        if candidate.is_file():
            return candidate
    return None


def load_fitted_image(path: Path | None, size: tuple[int, int]) -> Image.Image | None:
    """Load an image file and center-crop/resize it cleanly to size."""
    if path is None or not path.is_file():
        return None
    try:
        with Image.open(path) as raw:
            return ImageOps.fit(
                raw.convert("RGBA"),
                size,
                method=Image.Resampling.LANCZOS,
            )
    except Exception:
        return None


def blend(
    c1: tuple[int, int, int],
    c2: tuple[int, int, int],
    alpha: float,
    out_alpha: int = 255,
) -> tuple[int, int, int, int]:
    return (
        int(c1[0] * (1.0 - alpha) + c2[0] * alpha),
        int(c1[1] * (1.0 - alpha) + c2[1] * alpha),
        int(c1[2] * (1.0 - alpha) + c2[2] * alpha),
        out_alpha,
    )


def load_font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in BOLD_FONT_CANDIDATES if bold else REGULAR_FONT_CANDIDATES:
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def text_width(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
) -> float:
    bbox = draw.textbbox((0, 0), text, font=font)
    return float(bbox[2] - bbox[0])


def truncate_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_w: float,
) -> str:
    if text_width(draw, text, font) <= max_w:
        return text
    trimmed = text
    while trimmed and text_width(draw, trimmed + "...", font) > max_w:
        trimmed = trimmed[:-1]
    return (trimmed.rstrip() + "...") if trimmed else "..."


def build_gradient_backdrop(
    size: tuple[int, int],
    accent_rgb: tuple[int, int, int],
    *,
    accent_strength: float = 0.28,
) -> Image.Image:
    """Create a dark Kurumi-themed gradient backdrop with a subtle arcane motif fallback."""
    w, h = size
    bg = Image.new("RGBA", (w, h), BG_COLOR)
    draw = ImageDraw.Draw(bg)
    top_c = blend((24, 20, 30), accent_rgb, accent_strength)
    bot_c = (14, 12, 18, 255)
    denom = max(h - 1, 1)
    for y in range(h):
        t = y / denom
        draw.line([(0, y), (w, y)], fill=blend(top_c[:3], bot_c[:3], t))

    # Subtle decorative arcane rings so fallback artwork still feels cohesive and atmospheric
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    cx, cy = w // 2, int(h * 0.42)
    base_r = min(w, h) // 3
    for idx, mult in enumerate((1.0, 0.72, 1.32)):
        r = int(base_r * mult)
        alpha = 46 - idx * 10
        od.ellipse(
            (cx - r, cy - r, cx + r, cy + r),
            outline=(*accent_rgb, max(12, alpha)),
            width=2 if idx == 0 else 1,
        )
    # Four-point star rays
    for angle_deg in (0, 45, 90, 135):
        rad = math.radians(angle_deg)
        length = int(base_r * 1.15) if angle_deg % 90 == 0 else int(base_r * 0.78)
        dx = int(math.cos(rad) * length)
        dy = int(math.sin(rad) * length)
        od.line([(cx - dx, cy - dy), (cx + dx, cy + dy)], fill=(*accent_rgb, 26), width=1)

    return Image.alpha_composite(bg, overlay)


def apply_vertical_scrim(
    image: Image.Image,
    *,
    top_alpha: int = 70,
    mid_alpha: int = 35,
    bottom_alpha: int = 230,
    mid_ratio: float = 0.42,
) -> Image.Image:
    """Apply a smooth dark vertical scrim so foreground typography always pops."""
    w, h = image.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    mid_y = max(1, int(h * mid_ratio))
    for y in range(h):
        if y <= mid_y:
            t = y / mid_y
            a = int(top_alpha * (1.0 - t) + mid_alpha * t)
        else:
            t = (y - mid_y) / max(1, h - 1 - mid_y)
            a = int(mid_alpha * (1.0 - t) + bottom_alpha * t)
        draw.line([(0, y), (w, y)], fill=(12, 10, 16, max(0, min(255, a))))
    return Image.alpha_composite(image, overlay)


def draw_progress_bar(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    ratio: float,
    fill_rgba: tuple[int, int, int, int],
    *,
    track_rgba: tuple[int, int, int, int] = (255, 255, 255, 28),
    radius: int = 6,
) -> None:
    x1, y1, x2, y2 = box
    draw.rounded_rectangle(box, radius=radius, fill=track_rgba)
    clamped = min(1.0, max(0.0, ratio))
    fill_w = int((x2 - x1) * clamped)
    if fill_w >= max(4, radius):
        draw.rounded_rectangle((x1, y1, x1 + fill_w, y2), radius=radius, fill=fill_rgba)
    elif fill_w > 0:
        draw.rounded_rectangle((x1, y1, min(x2, x1 + max(4, radius)), y2), radius=radius, fill=fill_rgba)


def draw_pill(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    *,
    fill_rgba: tuple[int, int, int, int],
    outline_rgba: tuple[int, int, int, int],
    text_rgba: tuple[int, int, int, int] = TEXT_PRIMARY,
    pad_x: int = 14,
    height: int = 28,
) -> int:
    """Draw a rounded pill badge and return its rendered width."""
    tw = text_width(draw, text, font)
    pw = int(tw + pad_x * 2)
    draw.rounded_rectangle(
        (x, y, x + pw, y + height),
        radius=height // 2,
        fill=fill_rgba,
        outline=outline_rgba,
        width=1,
    )
    bbox = draw.textbbox((0, 0), text, font=font)
    th = bbox[3] - bbox[1]
    ty = y + (height - th) // 2 - bbox[1]
    draw.text((x + pad_x, ty), text, font=font, fill=text_rgba)
    return pw


def round_corners(image: Image.Image, radius: int) -> Image.Image:
    scale = 2
    w, h = image.size
    mask_hi = Image.new("L", (w * scale, h * scale), 0)
    ImageDraw.Draw(mask_hi).rounded_rectangle(
        (0, 0, w * scale - 1, h * scale - 1),
        radius=radius * scale,
        fill=255,
    )
    mask = mask_hi.resize((w, h), Image.Resampling.LANCZOS)
    result = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    result.paste(image, (0, 0), mask)
    return result


def encode_png(image: Image.Image) -> io.BytesIO:
    buf = io.BytesIO()
    image.save(buf, format="PNG", optimize=True)
    buf.seek(0)
    return buf
