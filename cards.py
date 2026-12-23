"""Картинки: стол дурака, комната и здание бизнеса рисуются на лету."""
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


def room(items, level: int) -> bytes:
    """Комната с купленными вещами; стены богаче с уровнем дома."""
    walls = ["#7a6a52", "#8c7b68", "#a89478", "#c3ad8f", "#cfc0a8", "#b9c7cf", "#aebfd6"]
    image = Image.new("RGB", (W, 500), walls[min(len(walls) - 1, (level - 1) // 2)])
    d = ImageDraw.Draw(image)
    d.rectangle((0, 340, W, 500), fill="#6b4a32")
    for y in range(372, 500, 32):
        d.line((0, y, W, y), fill="#5a3d29", width=2)
    # окно
    d.rounded_rectangle((330, 40, 470, 170), 8, fill="#8fd0f0", outline=WHITE, width=8)
    d.line((400, 40, 400, 170), fill=WHITE, width=6)
    d.line((330, 105, 470, 105), fill=WHITE, width=6)
    if "books" in items:
        d.rectangle((30, 60, 170, 200), fill="#5d3f28")
        for row in range(3):
            for i in range(9):
                color = ["#c0392b", "#2980b9", "#27ae60", "#f1c40f"][(row + i) % 4]
                d.rectangle((38 + i * 14, 70 + row * 43 + i % 3 * 4, 49 + i * 14, 105 + row * 43), fill=color)
    if "tv" in items:
        d.rounded_rectangle((560, 70, 770, 200), 10, fill=BLACK)
        d.rectangle((572, 82, 758, 188), fill="#3a7bd5")
        d.ellipse((640, 110, 690, 160), fill=GOLD)
    if "console" in items:
        d.rounded_rectangle((610, 210, 720, 232), 6, fill="#444b55")
        d.ellipse((625, 215, 637, 227), fill=RED)
    if "fridge" in items:
        d.rounded_rectangle((195, 150, 285, 350), 8, fill="#e8eef2", outline="#9aa7b0", width=3)
        d.line((195, 222, 285, 222), fill="#9aa7b0", width=3)
        d.line((270, 170, 270, 205), fill="#667", width=5)
        d.line((270, 240, 270, 290), fill="#667", width=5)
    if "stove" in items:
        d.rectangle((485, 250, 555, 350), fill="#d8d8d8", outline="#888", width=3)
        d.rectangle((495, 285, 545, 335), fill=BLACK)
        for x in (500, 530):
            d.ellipse((x, 242, x + 20, 252), fill=BLACK)
    if "aquarium" in items:
        d.rectangle((40, 250, 170, 330), fill="#4fc3e8", outline=WHITE, width=4)
        d.rectangle((50, 330, 160, 370), fill="#4a3020")
        for x, y, c in ((70, 270, "#ff8c00"), (115, 295, GOLD), (135, 265, RED)):
            d.ellipse((x, y, x + 24, y + 12), fill=c)
            d.polygon([(x, y + 6), (x - 9, y), (x - 9, y + 12)], fill=c)
    if "sofa" in items:
        d.rounded_rectangle((250, 320, 520, 400), 20, fill="#2e8b57")
        d.rounded_rectangle((235, 360, 535, 440), 18, fill="#257047")
        d.line((385, 325, 385, 435), fill="#1c5636", width=4)
    if "bed" in items:
        d.rectangle((590, 330, 610, 470), fill="#4a3020")
        d.rounded_rectangle((600, 380, 780, 455), 10, fill="#d65a6a")
        d.rounded_rectangle((612, 365, 670, 400), 10, fill=WHITE)
    if "computer" in items:
        d.rectangle((40, 420, 200, 434), fill="#3d2716")
        d.line((55, 434, 55, 490), fill="#3d2716", width=8)
        d.line((185, 434, 185, 490), fill="#3d2716", width=8)
        d.rounded_rectangle((75, 365, 160, 415), 5, fill=BLACK)
        d.rectangle((81, 371, 154, 409), fill="#39d98a")
        d.rectangle((110, 415, 126, 420), fill=BLACK)
    if "gym" in items:
        d.line((270, 470, 420, 470), fill="#c9ced4", width=8)
        for x in (270, 290, 400, 420):
            d.ellipse((x - 9, 448, x + 9, 492), fill=BLACK)
    return png(image)


def building(level: int, upgrades, big: bool) -> bytes:
    """Здание бизнеса: этажи растут с уровнем, улучшения видны снаружи."""
    image = Image.new("RGB", (W, 500), "#8fc7e8")
    d = ImageDraw.Draw(image)
    d.ellipse((60, 40, 140, 120), fill=GOLD)
    d.rectangle((0, 430, W, 500), fill="#6f7a5a")
    width = 340 if big else 260
    x = (W - width) // 2
    floors = min(level, 10)
    top = 430 - 60 - floors * 32
    d.rectangle((x, top, x + width, 430), fill="#b5654a" if not big else "#7d8aa0", outline=BLACK, width=3)
    for floor in range(floors):
        y = 430 - 90 - floor * 32
        for i in range(x + 20, x + width - 30, 42):
            d.rectangle((i, y, i + 24, y + 20), fill="#ffe9a3" if (i + floor) % 3 else "#dff4ff")
    d.rectangle((W // 2 - 24, 378, W // 2 + 24, 430), fill="#4a3020")
    d.polygon([(x - 14, top), (x + width + 14, top), (x + width - 20, top - 26), (x + 20, top - 26)], fill="#5b3a4a")
    if "ads" in upgrades:
        d.rectangle((x + width + 40, 250, x + width + 180, 330), fill=WHITE, outline=RED, width=6)
        d.line((x + width + 110, 330, x + width + 110, 430), fill=BLACK, width=8)
        suit(d, 1, x + width + 110, 290, 26)
    if "staff" in upgrades:
        for i, color in enumerate(("#c0392b", "#2980b9", "#27ae60")):
            px = x - 130 + i * 40
            d.ellipse((px, 370, px + 22, 392), fill="#f1c9a5")
            d.rounded_rectangle((px - 3, 392, px + 25, 440), 8, fill=color)
    if "equip" in upgrades:
        d.rectangle((x + 40, top - 70, x + 70, top - 26), fill="#666f7a")
        for k in range(3):
            d.ellipse((x + 45 + k * 18, top - 100 - k * 14, x + 75 + k * 24, top - 74 - k * 12), fill="#e6e6e6")
    if "guard" in upgrades:
        px = W // 2 + 60
        d.ellipse((px, 376, px + 22, 398), fill="#f1c9a5")
        d.rounded_rectangle((px - 4, 398, px + 26, 446), 8, fill=BLACK)
        d.rectangle((px - 2, 368, px + 24, 380), fill="#23395d")
    if "manager" in upgrades:
        d.rounded_rectangle((90, 440, 210, 480), 12, fill="#23395d")
        for wx in (100, 176):
            d.ellipse((wx, 468, wx + 26, 494), fill=BLACK)
        d.rounded_rectangle((116, 420, 186, 446), 10, fill="#3f5f8f")
    return png(image)
