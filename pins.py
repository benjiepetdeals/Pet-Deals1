"""Draws the vertical image used for each Pinterest Pin."""

import io
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

WIDTH, HEIGHT = 1000, 1500  # Pinterest's recommended 2:3 shape
FONT_FILE = Path(__file__).resolve().parent / "fonts" / "Inter-ExtraBold.otf"
CREAM, WHITE, DARK = "#fff6e3", "#ffffff", "#17251f"
# (background, accent) pairs; each product always gets the same one.
PALETTES = [("#14573f", "#ffcf70"), ("#7a2f1d", "#ffc58a"), ("#234a78", "#ffd36e"), ("#5b2f63", "#ffc2a8")]


def animals_in(text):
    """Say who a deal is for: {"Dog"}, {"Cat"}, both, or neither (such as aquariums)."""
    words = {"Dog": r"\b(dogs?|pupp(y|ies)|canine)\b", "Cat": r"\b(cats?|kittens?|kitty|catnip|feline)\b"}
    found = {animal for animal, pattern in words.items() if re.search(pattern, text, re.IGNORECASE)}
    if not found and re.search(r"\bpets?\b", text, re.IGNORECASE):
        return set(words)
    return found


def font(size):
    return ImageFont.truetype(str(FONT_FILE), size)


def wrap(draw, text, face, width):
    lines = [""]
    for word in text.split():
        trial = f"{lines[-1]} {word}".strip()
        if draw.textlength(trial, face) <= width or not lines[-1]:
            lines[-1] = trial
        else:
            lines.append(word)
    return lines


def fit_text(draw, text, width, height):
    """Return the largest font, its line height and the wrapped lines that fit."""
    for size in range(84, 39, -4):
        face, line_height = font(size), int(size * 1.2)
        lines = wrap(draw, text, face, width)
        if len(lines) * line_height <= height and all(draw.textlength(x, face) <= width for x in lines):
            return face, line_height, lines
    lines = lines[: height // line_height]
    while lines[-1] and draw.textlength(lines[-1] + "…", face) > width:
        lines[-1] = lines[-1][:-1]
    lines[-1] += "…"
    return face, line_height, lines


def draw_animal(image, kind, accent):
    """Draw a simple dog face, cat face or paw print, four times too large for smooth edges."""
    scale = 4
    art = Image.new("RGBA", (440 * scale, 400 * scale))
    pen = ImageDraw.Draw(art)

    def oval(x1, y1, x2, y2, color):
        pen.ellipse([v * scale for v in (x1, y1, x2, y2)], fill=color)

    def shape(points, color):
        pen.polygon([(x * scale, y * scale) for x, y in points], fill=color)

    def line(points, width=7):
        pen.line([(x * scale, y * scale) for x, y in points], fill=DARK, width=width * scale)

    if kind == "Pet":
        oval(125, 190, 315, 370, accent)
        for x, y in ((50, 125), (135, 45), (230, 45), (315, 125)):
            oval(x, y, x + 78, y + 108, accent)
    else:
        if kind == "Cat":
            shape([(78, 200), (88, 22), (215, 105)], accent)
            shape([(362, 200), (352, 22), (225, 105)], accent)
            shape([(108, 140), (114, 72), (165, 106)], CREAM)
            shape([(332, 140), (326, 72), (275, 106)], CREAM)
            oval(70, 75, 370, 365, accent)
            oval(150, 225, 290, 340, CREAM)
        else:
            oval(80, 45, 360, 365, accent)
            oval(28, 60, 138, 290, CREAM)
            oval(302, 60, 412, 290, CREAM)
            oval(140, 200, 300, 350, CREAM)
        oval(143, 165, 177, 205, DARK)
        oval(263, 165, 297, 205, DARK)
        if kind == "Cat":
            shape([(203, 243), (237, 243), (220, 262)], DARK)
            for side in (-1, 1):
                for start, end in ((262, 250), (280, 284)):
                    line([(220 + side * 82, start), (220 + side * 172, end)], 5)
        else:
            oval(190, 222, 250, 264, DARK)
        line([(220, 255), (220, 290)])
        pen.arc([v * scale for v in (180, 268, 220, 308)], 0, 170, fill=DARK, width=7 * scale)
        pen.arc([v * scale for v in (220, 268, 260, 308)], 10, 180, fill=DARK, width=7 * scale)
    art = art.resize((440, 400), Image.LANCZOS)
    image.paste(art, ((WIDTH - 440) // 2, 215), art)


def draw_pin(path, asin, name, site_title, site_address):
    """Save the Pin image. No price is shown, because Pins outlive prices."""
    background, accent = PALETTES[sum(map(ord, asin)) % len(PALETTES)]
    animals = animals_in(name)
    kind = animals.pop() if len(animals) == 1 else "Pet"

    image = Image.new("RGB", (WIDTH, HEIGHT), background)
    pen = ImageDraw.Draw(image)
    middle = WIDTH // 2
    pen.text((middle, 130), f"{kind.upper()} DEAL", accent, font(76), anchor="mm")
    draw_animal(image, kind, accent)

    pen.rounded_rectangle((60, 670, WIDTH - 60, 1180), 40, fill=WHITE)
    face, line_height, lines = fit_text(pen, name, WIDTH - 220, 430)
    y = 925 - (len(lines) - 1) * line_height / 2
    for text in lines:
        pen.text((middle, y), text, DARK, face, anchor="mm")
        y += line_height

    pen.rounded_rectangle((210, 1235, WIDTH - 210, 1335), 50, fill=accent)
    pen.text((middle, 1285), "See today's price", DARK, font(46), anchor="mm")
    pen.text((middle, 1400), site_title, WHITE, font(38), anchor="mm")
    pen.text((middle, 1450), f"{site_address}  •  #ad", CREAM, font(24), anchor="mm")

    path.parent.mkdir(parents=True, exist_ok=True)
    # A small color palette keeps files, and so the repository, small.
    image.quantize(48, dither=Image.Dither.NONE).save(path, optimize=True)


def card_image(path):
    """Cut the wide product-name panel out of a Pin, as PNG bytes for a link card."""
    data = io.BytesIO()
    with Image.open(path) as pin:
        pin.crop((0, 663, WIDTH, 1187)).save(data, "PNG", optimize=True)
    return data.getvalue()
