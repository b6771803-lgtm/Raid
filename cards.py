"""Картинки для дурака: стол и карты рисуются на лету."""
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

RANKS = ["6", "7", "8", "9", "10", "J", "Q", "K", "A"]
W, CARD_W, CARD_H = 800, 90, 126
FELT, FELT_DARK = (24, 110, 68), (17, 82, 50)
RED, BLACK = (208, 32, 52), (28, 30, 36)
GOLD, WHITE = (245, 196, 60), (250, 250, 246)


def font(size: int):
    return ImageFont.load_default(size)


def suit(d: ImageDraw.ImageDraw, kind: int, x: int, y: int, s: int):
    """Масть в квадрате со стороной 2s и центром (x, y): пики, черви, бубны, трефы."""
    color = RED if kind in (1, 2) else BLACK

    def dot(cx, cy, r):
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=color)

    stem = [(x, y), (x - s * .35, y + s), (x + s * .35, y + s)]
    if kind == 1:
        dot(x - s * .48, y - s * .35, s * .52)
        dot(x + s * .48, y - s * .35, s * .52)
        d.polygon([(x - s * .97, y - s * .15), (x + s * .97, y - s * .15), (x, y + s)], fill=color)
    elif kind == 2:
        d.polygon([(x, y - s), (x + s * .75, y), (x, y + s), (x - s * .75, y)], fill=color)
    elif kind == 0:
        dot(x - s * .48, y + s * .2, s * .48)
        dot(x + s * .48, y + s * .2, s * .48)
        d.polygon([(x - s * .93, y + s * .05), (x + s * .93, y + s * .05), (x, y - s)], fill=color)
        d.polygon(stem, fill=color)
    else:
        dot(x, y - s * .5, s * .45)
        dot(x - s * .5, y + s * .15, s * .45)
        dot(x + s * .5, y + s * .15, s * .45)
        dot(x, y, s * .25)
        d.polygon(stem, fill=color)


def face(d, card: int, x: int, y: int, trump: bool = False):
    kind, rank = card // 9, RANKS[card % 9]
    color = RED if kind in (1, 2) else BLACK
    d.rounded_rectangle((x + 3, y + 4, x + CARD_W + 3, y + CARD_H + 4), 10, fill=FELT_DARK)
    d.rounded_rectangle((x, y, x + CARD_W, y + CARD_H), 10, fill=WHITE,
                        outline=GOLD if trump else (190, 190, 190), width=5 if trump else 1)
    d.text((x + 9, y + 5), rank, font=font(30), fill=color)
    suit(d, kind, x + 21, y + 50, 10)
    suit(d, kind, x + CARD_W // 2 + 8, y + CARD_H - 40, 25)


def back(d, x: int, y: int, w: int = CARD_W, h: int = CARD_H):
    d.rounded_rectangle((x, y, x + w, y + h), 8, fill=(150, 30, 46), outline=WHITE, width=3)
    d.rounded_rectangle((x + 8, y + 8, x + w - 8, y + h - 8), 5, outline=GOLD, width=2)


def png(image: Image.Image) -> bytes:
    out = BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def table(trump_card: int, deck: int, discard: int, others: list[tuple[int, int, str]],
          pairs: list, hand: list[int], playable: set[int]) -> bytes:
    """others: (номер места, карт на руках, роль: "attack" / "defend" / "")."""
    trump = trump_card // 9
    seats_rows = (len(others) + 5) // 6
    hand_rows = max(1, (len(hand) + 7) // 8)
    seats_y = 16
    deck_y = seats_y + seats_rows * 110 + 10
    table_y = deck_y + CARD_H + 30
    hand_y = table_y + 2 * (CARD_H + 30) + 20
    image = Image.new("RGB", (W, hand_y + hand_rows * (CARD_H + 18) + 14), FELT)
    d = ImageDraw.Draw(image)

    # Соперники: номер места совпадает с номером в подписи
    for i, (number, count, role) in enumerate(others):
        row = i // 6
        in_row = min(6, len(others) - row * 6)
        x = (W - in_row * 128) // 2 + (i % 6) * 128
        y = seats_y + row * 110
        color = GOLD if role == "attack" else (90, 190, 255) if role == "defend" else None
        if color:
            d.rounded_rectangle((x + 6, y, x + 122, y + 100), 10, outline=color, width=4)
        for k in range(min(count, 5)):
            back(d, x + 16 + k * 10, y + 12, 36, 52)
        d.text((x + 100, y + 38), str(count), font=font(28), fill=WHITE, anchor="mm")
        d.text((x + 64, y + 83), f"#{number}", font=font(22), fill=color or WHITE, anchor="mm")

    # Козырь, колода и бито
    if deck:
        face(d, trump_card, 126, deck_y, trump=True)
        for k in range(min(3, deck)):
            back(d, 24 + k * 4, deck_y - k * 3)
    else:
        suit(d, trump, 70, deck_y + 62, 40)
    d.text((244, deck_y + 62), f"x{deck}", font=font(34), fill=WHITE, anchor="lm")
    if discard:
        for k in range(min(4, discard)):
            back(d, 660 + k * 7, deck_y + k * 2)
    d.text((640, deck_y + 62), f"x{discard}", font=font(34), fill=WHITE, anchor="rm")

    d.line((30, table_y - 14, W - 30, table_y - 14), fill=FELT_DARK, width=4)
    for i, (attack, defence) in enumerate(pairs):
        x = 70 + (i % 3) * 250
        y = table_y + (i // 3) * (CARD_H + 30)
        face(d, attack, x, y, attack // 9 == trump)
        if defence is not None:
            face(d, defence, x + 46, y + 22, defence // 9 == trump)

    d.line((30, hand_y - 14, W - 30, hand_y - 14), fill=FELT_DARK, width=4)
    for i, card in enumerate(hand):
        row = i // 8
        in_row = min(8, len(hand) - row * 8)
        x = (W - in_row * 97) // 2 + (i % 8) * 97
        y = hand_y + row * (CARD_H + 18) + (0 if card in playable else 10)
        face(d, card, x, y, card // 9 == trump)
    return png(image)


def banner() -> bytes:
    """Шапка меню дурака."""
    image = Image.new("RGB", (W, 360), FELT)
    d = ImageDraw.Draw(image)
    d.rounded_rectangle((12, 12, W - 12, 348), 26, outline=GOLD, width=6)
    d.text((W // 2, 62), "DURAK", font=font(64), fill=GOLD, anchor="mm")
    for i, card in enumerate((8, 17, 26, 35)):
        face(d, card, 190 + i * 110, 120 + abs(i * 2 - 3) * 8)
    for i in range(4):
        x = 280 + i * 80
        d.ellipse((x - 30, 278, x + 30, 338), fill=WHITE)
        suit(d, i, x, 308, 18)
    return png(image)
