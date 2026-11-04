from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


_CARD_IMAGE = Path(__file__).parent / "assets" / "pnl_card.png"
_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
)


def render_pnl_card(pnl_sol: float, sol_usd: float | None) -> BytesIO:
    """Render the signed USD estimate over the P/L placeholder on the card."""
    pnl_usd = pnl_sol * sol_usd if sol_usd and sol_usd > 0 else None
    value = (
        f"{'+' if pnl_usd > 0 else '-' if pnl_usd < 0 else ''}"
        f"{abs(pnl_usd):,.2f}"
        if pnl_usd is not None
        else "N/A"
    )

    with Image.open(_CARD_IMAGE) as source:
        image = source.convert("RGBA")

    # Cover the artwork's dash placeholder without obscuring the chart.
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    overlay_draw = ImageDraw.Draw(overlay)
    overlay_draw.rounded_rectangle(
        (250, 640, 770, 770),
        radius=20,
        fill=(0, 4, 18, 255),
    )
    image = Image.alpha_composite(image, overlay)

    draw = ImageDraw.Draw(image)
    font = _load_font(88)
    while draw.textbbox((0, 0), value, font=font)[2] > 410 and font.size > 42:
        font = _load_font(font.size - 4)

    draw.text(
        (535, 704),
        value,
        font=font,
        fill=(255, 255, 255, 255) if pnl_usd is None or pnl_usd >= 0
        else (255, 100, 115, 255),
        anchor="mm",
    )

    output = BytesIO()
    image.convert("RGB").save(output, format="PNG", optimize=False)
    output.seek(0)
    output.name = "pnl-card.png"
    return output


def _load_font(size: int):
    for font_path in _FONT_CANDIDATES:
        if Path(font_path).is_file():
            return ImageFont.truetype(font_path, size=size)
    return ImageFont.load_default(size=size)


def build_pnl_caption(
    title: str,
    symbol: str,
    pnl_sol: float,
    pnl_percent: float,
    sol_usd: float | None,
    details: tuple[str, ...] = (),
    note: str | None = None,
) -> str:
    """Format the closed-trade details shown below the P/L card."""
    pnl_sign = "+" if pnl_sol > 0 else ""
    clean_symbol = str(symbol or "TOKEN").replace("`", "")
    lines = [
        f"*{title}*",
        f"Token: `{clean_symbol}`",
        (
            f"Realized P/L: `{pnl_sign}{pnl_sol:.4f} SOL "
            f"({pnl_percent:+.2f}%)`"
        ),
    ]

    if sol_usd and sol_usd > 0:
        usd_pnl = pnl_sol * sol_usd
        usd_sign = "+" if usd_pnl > 0 else "-" if usd_pnl < 0 else ""
        lines.append(
            f"USD estimate at current SOL rate: "
            f"`{usd_sign}${abs(usd_pnl):,.2f}`"
        )
        lines.append("_USD is converted at the current rate, not the trade-time rate._")
    else:
        lines.append("USD estimate: `unavailable`")

    lines.extend(details)
    if note:
        lines.append(f"_{note}_")
    return "\n\n".join(lines)
