"""Бизнесы: уровни, улучшения, акции. Доход копится, пока не заберёшь."""
import time
from datetime import datetime

import aiosqlite
from aiogram import F, Router
from aiogram.types import CallbackQuery, Message

import board
import cards
from economy import DB_NAME, kb

BUSINESS_BUTTON = "💼 Бизнес"
MAX_LEVEL = 10
ACTION_COOLDOWN = 4 * 3600
ACTION_HOURS = 2          # акция приносит столько часов дохода сразу
BIG_PRICE = 100_000       # с этой цены здание на картинке крупнее

# id: (значок, название, цена, золота в час на 1 уровне, описание)
BUSINESSES = {
    "lemon": ("🍋", "Лоток с лимонадом", 800, 12, "Кислый, но единственный холодный напиток в округе."),
    "water": ("💧", "Добыча воды", 2000, 28, "Насос качает чистую воду из старой скважины."),
    "bakery": ("🥖", "Пекарня", 3500, 45, "Лепёшки из грибной муки, очередь с утра."),
    "scrap": ("🔩", "Металлолом", 5000, 65, "Разборка руин: медь, сталь и редкая электроника."),
    "wash": ("🧽", "Автомойка", 7000, 82, "Смывает радиоактивную пыль с машин рейдеров."),
    "farm": ("🍄", "Грибная ферма", 9000, 100, "Тёмные тоннели, влажный воздух, отличный урожай."),
    "bar": ("🍺", "Бар «Радиация»", 16000, 170, "Самогон, слухи и драки по пятницам."),
    "pharmacy": ("💊", "Аптека", 22000, 230, "Стимпаки и таблетки от всего сразу."),
    "workshop": ("🛠", "Мастерская", 30000, 300, "Чинит оружие и технику всему Убежищу."),
    "clinic": ("🏥", "Подпольная клиника", 45000, 420, "Лечит без лишних вопросов."),
    "casino": ("🎰", "Казино", 70000, 650, "Заведение всегда в плюсе."),
    "hotel": ("🏨", "Отель", 95000, 850, "Чистые простыни для караванщиков."),
    "factory": ("🏭", "Завод стимуляторов", 130000, 1100, "Конвейер работает круглые сутки."),
    "radio": ("📻", "Радиостанция", 180000, 1500, "Музыка и реклама на всю пустошь."),
    "arena": ("🏟", "Арена боёв", 220000, 1800, "Билеты, ставки и чемпионы."),
    "lab": ("🧪", "Секретная лаборатория", 400000, 3000, "Что здесь делают, знать не надо."),
    "mine": ("⛏", "Урановый рудник", 550000, 4000, "Светится в темноте и хорошо продаётся."),
    "oil": ("🛢", "Нефтяная вышка", 750000, 5200, "Топливо дороже золота."),
    "robots": ("🤖", "Завод роботов", 1100000, 7600, "Роботы собирают роботов."),
    "empire": ("🌐", "Торговая империя", 1500000, 10000, "Караваны во все поселения."),
    "tv_station": ("📺", "Телецентр", 2200000, 14500, "Единственный канал, и он твой."),
    "bank": ("🏦", "Банк Убежища", 3000000, 20000, "Чужие деньги работают на тебя."),
    "reactor": ("☢️", "Реактор", 5000000, 32000, "Свет для половины пустоши."),
    "spaceport": ("🚀", "Космопорт", 7000000, 45000, "Билеты с этой планеты."),
    "orbital": ("🛰", "Орбитальная верфь", 15000000, 95000, "Корабли строят прямо на орбите."),
}

# id: (значок и название, доля цены, прибавка к доходу, с какого уровня)
IMPROVEMENTS = {
    "staff": ("👷 Персонал", 0.4, 0.15, 1),
    "ads": ("📣 Реклама", 0.25, 0.10, 2),
    "equip": ("⚙️ Оборудование", 0.6, 0.20, 3),
    "guard": ("🛡 Охрана", 0.2, 0.05, 4),
    "manager": ("🕴 Управляющий", 1.0, 0.25, 5),
}

router = Router()


async def init_business(db: aiosqlite.Connection):
    await db.execute("""
        CREATE TABLE IF NOT EXISTS user_businesses (
            user_id INTEGER,
            business_id TEXT,
            PRIMARY KEY (user_id, business_id)
        )
    """)
    for column in ("level INTEGER DEFAULT 1", "upgrades TEXT DEFAULT ''", "collected_at REAL",
                   "action_at REAL DEFAULT 0"):
        try:
            await db.execute(f"ALTER TABLE user_businesses ADD COLUMN {column}")
        except aiosqlite.OperationalError:
            pass  # колонка уже есть
    # Старые бизнесы копили доход от users.last_business
    async with db.execute("SELECT b.user_id, b.business_id, u.last_business FROM user_businesses b "
                          "LEFT JOIN users u USING (user_id) WHERE b.collected_at IS NULL") as cur:
        rows = [tuple(r) for r in await cur.fetchall()]
    for user_id, business_id, last in rows:
        try:
            since = datetime.fromisoformat(last).timestamp()
        except (TypeError, ValueError):
            since = time.time()
        await db.execute("UPDATE user_businesses SET collected_at=? WHERE user_id=? AND business_id=?",
                         (since, user_id, business_id))
    await db.commit()


def upgrades_of(row: dict) -> set[str]:
    return set(filter(None, (row["upgrades"] or "").split(",")))


def income(key: str, level: int, upgrades) -> int:
    """Золота в час."""
    bonus = 1 + sum(IMPROVEMENTS[u][2] for u in upgrades if u in IMPROVEMENTS)
    return int(BUSINESSES[key][3] * (1 + 0.5 * (level - 1)) * bonus)


def pending(row: dict, now: float) -> int:
    per_hour = income(row["business_id"], row["level"], upgrades_of(row))
    return int(max(0, now - row["collected_at"]) * per_hour / 3600)


def upgrade_price(key: str, level: int) -> int:
    return int(BUSINESSES[key][2] * 0.6 * level)


def improvement_price(key: str, improvement: str) -> int:
    return int(BUSINESSES[key][2] * IMPROVEMENTS[improvement][1])


async def owned(user_id: int) -> dict[str, dict]:
    async with aiosqlite.connect(DB_NAME) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM user_businesses WHERE user_id=?", (user_id,)) as cur:
            return {r["business_id"]: dict(r) for r in await cur.fetchall() if r["business_id"] in BUSINESSES}


async def gold_of(user_id: int) -> int | None:
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT COALESCE(gold,0) FROM users WHERE user_id=?", (user_id,)) as cur:
            row = await cur.fetchone()
    return row[0] if row else None


async def _pay(db, user_id: int, amount: int):
    await db.execute("UPDATE users SET gold=COALESCE(gold,0)+? WHERE user_id=?", (amount, user_id))


async def _take(db, user_id: int, price: int) -> bool:
    cur = await db.execute("UPDATE users SET gold=gold-? WHERE user_id=? AND gold>=?", (price, user_id, price))
    return cur.rowcount == 1


async def buy(user_id: int, key: str, now: float) -> str | None:
    """Возвращает текст ошибки."""
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute("INSERT OR IGNORE INTO user_businesses (user_id, business_id, collected_at) "
                               "VALUES (?,?,?)", (user_id, key, now))
        if cur.rowcount != 1:
            return "Уже куплено"
        if not await _take(db, user_id, BUSINESSES[key][2]):
            return "Мало золота!"   # без commit вставка откатится
        await db.commit()
    return None


async def collect(user_id: int, now: float, only: str | None = None) -> int:
    total = 0
    mine = await owned(user_id)
    async with aiosqlite.connect(DB_NAME) as db:
        for key, row in mine.items():
            earned = pending(row, now)
            if not earned or (only and key != only):
                continue
            cur = await db.execute("UPDATE user_businesses SET collected_at=? WHERE user_id=? AND business_id=? "
                                   "AND collected_at=?", (now, user_id, key, row["collected_at"]))
            if cur.rowcount == 1:
                await _pay(db, user_id, earned)
                total += earned
        await db.commit()
    return total


async def improve(user_id: int, key: str, what: str, now: float) -> str:
    """what: "level" или ключ улучшения. Накопленное выплачивается по старой ставке."""
    row = (await owned(user_id)).get(key)
    if not row:
        return "Сначала купи этот бизнес"
    level, upgrades = row["level"], upgrades_of(row)
    if what == "level":
        if level >= MAX_LEVEL:
            return "Уже максимальный уровень"
        price, level = upgrade_price(key, level), level + 1
    elif what in IMPROVEMENTS and what not in upgrades:
        if level < IMPROVEMENTS[what][3]:
            return f"Нужен {IMPROVEMENTS[what][3]} уровень бизнеса"
        price = improvement_price(key, what)
        upgrades.add(what)
    else:
        return "Уже есть"
    earned = pending(row, now)
    async with aiosqlite.connect(DB_NAME) as db:
        if not await _take(db, user_id, price):
            return "Мало золота!"
        cur = await db.execute(
            "UPDATE user_businesses SET level=?, upgrades=?, collected_at=? WHERE user_id=? AND business_id=? "
            "AND level=? AND upgrades=? AND collected_at=?",
            (level, ",".join(sorted(upgrades)), now, user_id, key,
             row["level"], row["upgrades"], row["collected_at"]))
        if cur.rowcount != 1:
            return "Попробуй ещё раз"
        await _pay(db, user_id, earned)
        await db.commit()
    done = f"Уровень {level}!" if what == "level" else f"{IMPROVEMENTS[what][0]} — готово!"
    return done + (f"\nЗаодно забрано {earned}💰" if earned else "")


async def action(user_id: int, key: str, now: float) -> str:
    row = (await owned(user_id)).get(key)
    if not row:
        return "Сначала купи этот бизнес"
    left = int(row["action_at"] + ACTION_COOLDOWN - now)
    if left > 0:
        return f"Следующая акция через {left // 3600} ч {left % 3600 // 60} мин"
    bonus = income(key, row["level"], upgrades_of(row)) * ACTION_HOURS
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute("UPDATE user_businesses SET action_at=? WHERE user_id=? AND business_id=? "
                               "AND action_at=?", (now, user_id, key, row["action_at"]))
        if cur.rowcount != 1:
            return "Уже проведена"
        await _pay(db, user_id, bonus)
        await db.commit()
    return f"🎯 Акция удалась: +{bonus}💰"


# ====================== МЕНЮ ======================

async def list_view(user_id: int, now: float):
    mine = await owned(user_id)
    gold = await gold_of(user_id)
    per_hour = sum(income(k, r["level"], upgrades_of(r)) for k, r in mine.items())
    ready = sum(pending(r, now) for r in mine.values())
    lines = [f"💼 <b>Твои бизнесы</b> ({len(mine)}/{len(BUSINESSES)})",
             f"Золото: {gold}💰 · доход {per_hour}💰/час · накоплено {ready}💰\n"]
    rows = [[(f"💰 Забрать всё {ready}", "bz:all")]] if ready else []
    buttons = []
    for key, (emoji, title, price, base, _) in BUSINESSES.items():
        if key in mine:
            row = mine[key]
            lines.append(f"✅ {emoji} <b>{title}</b> · ур. {row['level']} · "
                         f"{income(key, row['level'], upgrades_of(row))}💰/ч")
            buttons.append((f"{emoji} {title}", f"bz:open:{key}"))
        else:
            lines.append(f"▫️ {emoji} {title} — {price}💰 · {base}💰/ч")
            buttons.append((f"🔒 {title}", f"bz:open:{key}"))
    rows += [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    return "\n".join(lines), kb(*rows)


async def card_view(user_id: int, key: str, now: float):
    """(текст, кнопки, картинка)."""
    emoji, title, price, base, about = BUSINESSES[key]
    row = (await owned(user_id)).get(key)
    gold = await gold_of(user_id)
    level = row["level"] if row else 1
    upgrades = upgrades_of(row) if row else set()
    lines = [f"{emoji} <b>{title}</b>", f"<i>{about}</i>\n"]
    rows = []
    if not row:
        lines += [f"Цена: {price}💰 (у тебя {gold}💰)", f"Доход: {base}💰/час на 1 уровне"]
        rows.append([(f"🛒 Купить за {price}💰", f"bz:buy:{key}")])
    else:
        per_hour = income(key, level, upgrades)
        lines += [f"⭐ Уровень {level}/{MAX_LEVEL} {'▰' * level}{'▱' * (MAX_LEVEL - level)}",
                  f"💵 Доход: {per_hour}💰/час · {per_hour * 24}💰/сутки",
                  f"💰 Накоплено: {pending(row, now)} · в кармане {gold}"]
        rows.append([("💰 Забрать", f"bz:take:{key}"), ("🔄 Обновить", f"bz:open:{key}")])
        if level < MAX_LEVEL:
            gain = income(key, level + 1, upgrades) - per_hour
            rows.append([(f"⬆️ Уровень {level + 1}: {upgrade_price(key, level)}💰 (+{gain}/ч)", f"bz:level:{key}")])
        left = int(row["action_at"] + ACTION_COOLDOWN - now)
        wait = f"через {left // 3600}ч {left % 3600 // 60}м" if left > 0 else f"+{per_hour * ACTION_HOURS}💰"
        rows.append([(f"🎯 Акция ({wait})", f"bz:act:{key}")])
    lines.append("\n<b>Улучшения:</b>")
    for what, (name, _, percent, need) in IMPROVEMENTS.items():
        cost = improvement_price(key, what)
        if what in upgrades:
            lines.append(f"✅ {name} +{int(percent * 100)}%")
            continue
        locked = level < need
        lines.append(f"▫️ {name} +{int(percent * 100)}% — {cost}💰" + (f" (с {need} ур.)" if locked else ""))
        if row and not locked:
            rows.append([(f"{name}: {cost}💰", f"bz:{what}:{key}")])
    rows.append([("⬅️ Все бизнесы", "bz:list")])
    image = cards.building(level, upgrades, price >= BIG_PRICE)
    return "\n".join(lines), kb(*rows), image


@router.message(F.text == BUSINESS_BUTTON)
async def menu(message: Message):
    if await gold_of(message.from_user.id) is None:
        return await message.answer("Сначала /start")
    text, markup = await list_view(message.from_user.id, time.time())
    await message.answer(text, reply_markup=markup, parse_mode="HTML")


@router.callback_query(F.data.startswith("bz:"))
async def business_action(callback: CallbackQuery):
    uid, now = callback.from_user.id, time.time()
    _, act, *rest = callback.data.split(":")
    key = rest[0] if rest else None
    if await gold_of(uid) is None or (key and key not in BUSINESSES):
        return await callback.answer("Сначала /start")
    note = None
    if act == "all":
        got = await collect(uid, now)
        note = f"+{got}💰" if got else "Пока пусто"
    elif act == "take":
        got = await collect(uid, now, key)
        note = f"+{got}💰" if got else "Пока пусто"
    elif act == "buy":
        note = await buy(uid, key, now) or f"Куплено: {BUSINESSES[key][1]}"
    elif act == "act":
        note = await action(uid, key, now)
    elif act == "level" or act in IMPROVEMENTS:
        note = await improve(uid, key, act, now)
    if key:
        text, markup, image = await card_view(uid, key, time.time())
    else:
        (text, markup), image = await list_view(uid, time.time()), None
    await board.card(callback, text, markup, image)
    await callback.answer(note, show_alert=bool(note))
