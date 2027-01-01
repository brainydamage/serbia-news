"""Карточка темы 1200×630 для превью ссылки в Telegram, WhatsApp и соцсетях (og:image страницы темы).

Рисует themes/theme_page.py при сборке, по одной на тему и язык → site/<lang>/plot/<sid>/card.png. Стороны — только
«писали / не писали», без чисел: так же, как на странице темы. Названия и цвета сторон берутся оттуда же, откуда
у сайта (sources.json, --c-<раздел> в template.html). Нужен Pillow; нет Pillow или шрифта — карточки пропускаются,
сборка не падает (render возвращает False, а страница остаётся без og:image).
"""
import re
import sys
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    Image = None

ROOT = Path(__file__).parent.parent
FONT = ROOT / "fonts" / "Nunito.ttf"  # Nunito, как на сайте (OFL); переменный шрифт — вес задаётся осью
ICON = ROOT / "static" / "apple-touch-icon.png"
W, H, X = 1200, 630, 80
BG, INK, MUTED, DIM, LINE, OFF = "#FAF7F2", "#2C2C2A", "#5F5E5A", "#888780", "#D3D1C7", "#B4B2A9"

_colors: dict[str, str] = {}


def colors() -> dict[str, str]:
    """Цвета разделов из template.html (--c-<раздел>)."""
    if not _colors:
        text = (ROOT / "vestomat" / "template.html").read_text("utf-8")
        _colors.update(re.findall(r"--c-([\w-]+):\s*(#[0-9a-fA-F]{6})", text))
    return _colors


def font(size: int, weight: int):
    f = ImageFont.truetype(str(FONT), size)
    f.set_variation_by_axes([weight])
    return f


def wrap(d, text: str, f, width: int) -> list[str]:
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if cur and d.textlength(trial, font=f) > width:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    return lines + [cur] if cur else lines


def render(path: Path, *, title: str, kicker: str, stats: str, label: str, sides: list[tuple[str, str, bool]],
           silent: str, footer: str, url: str) -> bool:
    """sides — (раздел, название, писали ли). True, если картинка записана."""
    if Image is None or not FONT.exists():
        return False
    try:
        im = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(im)
        icon = Image.open(ICON).convert("RGBA").resize((56, 56))
        im.paste(icon, (X, 60), icon)
        d.text((X + 72, 88), "Vestomat", font=font(30, 700), fill=INK, anchor="lm")
        d.text((W - X, 88), stats, font=font(26, 500), fill=MUTED, anchor="rm")
        d.text((X, 190), kicker, font=font(28, 500), fill=MUTED)
        for size in (68, 60, 54, 48):  # самый крупный шрифт, при котором заголовок помещается в две строки
            f = font(size, 800)
            lines = wrap(d, title, f, W - 2 * X)
            if len(lines) <= 2:
                break
        y = 236
        for line in lines[:3]:
            d.text((X, y), line, font=f, fill=INK)
            y += int(size * 1.2)
        y0 = 462
        d.text((X, y0), label, font=font(28, 500), fill=MUTED, anchor="lm")
        pal = colors()
        for i, (sec, name, wrote) in enumerate(sides):
            x, yy = X + 130 + (i % 2) * 430, y0 + (i // 2) * 44
            d.ellipse((x, yy - 9, x + 18, yy + 9), fill=pal.get(sec, DIM) if wrote else OFF)
            d.text((x + 28, yy), name if wrote else f"{name}: {silent}", font=font(28, 700 if wrote else 400),
                   fill=INK if wrote else DIM, anchor="lm")
        d.line((X, 550, W - X, 550), fill=LINE, width=2)
        d.text((X, 594), footer, font=font(26, 500), fill=MUTED, anchor="lm")
        d.text((W - X, 594), url, font=font(28, 700), fill=INK, anchor="rm")
        path.parent.mkdir(parents=True, exist_ok=True)
        im.save(path, optimize=True)
        return True
    except Exception as ex:  # картинка — украшение: не получилась, страница темы всё равно нужна
        print(f"Карточка темы {path.parent.name}: {ex}", file=sys.stderr)
        return False
