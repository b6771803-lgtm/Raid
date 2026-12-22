"""Обстановка дома, детдом, налоги на приёмного ребёнка и воспитание."""
import random
import time
from html import escape

import aiosqlite
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery

from economy import DB_NAME, give_gold, kb, take_gold

CHILD_COOLDOWN = 30 * 60          # между попытками завести ребёнка
ADOPT_PRICE = 500
CHILD_TAX = 150                   # в сутки за приёмного
TAX_GRACE = 3                     # суток долга до возврата в детдом
DAY = 86_400
ADULT_AGE = 12

# id: (название, цена, уровень дома, кнопка действия, пауза в секундах, что даёт)
ITEMS = {
    "sofa": ("🛋 Диван", 800, 1, "Полежать на диване", 1800, "+15⚡ и +50 HP"),
    "bed": ("🛏 Кровать", 1000, 1, "Поспать", 7200, "HP полностью"),
    "tv": ("📺 Телевизор", 1500, 1, "Смотреть телевизор", 3600, "+25⚡"),
    "fridge": ("🧊 Холодильник", 2500, 1, "Перекусить", 3600, "+150 HP, ребёнок сыт"),
    "aquarium": ("🐠 Аквариум", 3000, 2, "Покормить рыбок", 43200, "1–3💎"),
    "computer": ("💻 Компьютер", 4000, 2, "Поработать за компьютером", 10800, "200–500💰"),
    "console": ("🎮 Приставка", 6000, 3, "Поиграть с ребёнком", 3600, "+30 опыта ребёнку"),
}

# id: (кнопка, цена, опыт, сытость)
LESSONS = {
    "walk": ("🌳 Прогулка", 0, 8, -5),
    "sport": ("⚽ Секция", 150, 25, -20),
    "school": ("🏫 Школа", 400, 45, -15),
    "soup": ("🍲 Суп", 50, 0, 40),
    "feast": ("🍕 Пицца", 120, 5, 100),
}

# Кто сейчас в детдоме: имя и характер
ORPHANS = ["Тоша — тихий", "Лиза — упрямая", "Гриша — изобретатель", "Яна — певунья",
           "Боря — боец", "Нюта — мечтательница", "Федя — хитрец", "Зоя — отличница"]

router = Router()


async def init_household(db: aiosqlite.Connection):
    await db.execute("""
        CREATE TABLE IF NOT EXISTS home_items (
            user_id INTEGER,
            item_id TEXT,
            used_at REAL DEFAULT 0,
            PRIMARY KEY (user_id, item_id)
        )
    """)
    # child_solo — ребёнок только у одного; child_tax_at — отмечен у того, кто платит налог
    for column in ("child_solo INTEGER DEFAULT 0", "child_tax_at REAL"):
        try:
            await db.execute(f"ALTER TABLE users ADD COLUMN {column}")
        except aiosqlite.OperationalError:
            pass  # колонка уже есть
    await db.commit()


async def _user(db, user_id: int) -> dict | None:
    db.row_factory = aiosqlite.Row
    async with db.execute("SELECT * FROM users WHERE user_id=?", (user_id,)) as cur:
        row = await cur.fetchone()
    return dict(row) if row else None


async def user(user_id: int) -> dict | None:
    async with aiosqlite.connect(DB_NAME) as db:
        return await _user(db, user_id)


def co_parent(u: dict, partner: dict | None) -> bool:
    """Ребёнок общий: такой же есть у супруга."""
    return bool(partner and u.get("child_name") and not u.get("child_solo")
                and not partner.get("child_solo") and partner.get("child_name") == u["child_name"])


async def parents(u: dict) -> list[int]:
    partner = await user(u["partner_id"]) if u.get("partner_id") else None
    return [u["user_id"], partner["user_id"]] if co_parent(u, partner) else [u["user_id"]]


async def raise_child(user_id: int, exp: int, hunger: int) -> str | None:
    """Меняет опыт и сытость ребёнка у всех его родителей. Возвращает, что получилось."""
    u = await user(user_id)
    if not u or not u.get("child_name") or u.get("child_grown"):
        return None
    old = 100 if u.get("child_hunger") is None else u["child_hunger"]
    full = max(0, min(100, old + hunger))
    years, rest = divmod((u.get("child_exp") or 0) + exp, 100)
    age = (u.get("child_age") or 0) + years
    grown = age >= ADULT_AGE
    ids = await parents(u)
    async with aiosqlite.connect(DB_NAME) as db:
        for uid in ids:
            await db.execute("UPDATE users SET child_exp=?, child_age=?, child_hunger=?, child_grown=? "
                             "WHERE user_id=?", (rest, age, full, int(grown), uid))
            if grown:
                await db.execute("UPDATE users SET attack=COALESCE(attack,16)+20, max_hp=COALESCE(max_hp,130)+50, "
                                 "hp=COALESCE(hp,0)+50, child_tax_at=NULL WHERE user_id=?", (uid,))
        await db.commit()
    if grown:
        return f"🎉 {u['child_name']} вырос! Родителям +20 атаки и +50 HP."
    return f"{u['child_name']}: возраст {age}, опыт {rest}/100, сытость {full}/100"


# ====================== ВОСПИТАНИЕ ======================

def care_kb():
    buttons = [(f"{title} {price}💰" if price else title, f"ch:{key}") for key, (title, price, _, _) in LESSONS.items()]
    return kb(buttons[:3], buttons[3:])


@router.callback_query(F.data == "care")
async def care_menu(callback: CallbackQuery):
    u = await user(callback.from_user.id)
    if not u or not u.get("child_name") or u.get("child_grown"):
        return await callback.answer("Растить некого", show_alert=True)
    lines = [f"🧸 <b>{escape(u['child_name'])}</b> — возраст {u.get('child_age') or 0}/{ADULT_AGE}",
             f"Опыт {u.get('child_exp') or 0}/100 · сытость {u.get('child_hunger')}/100\n"]
    for title, price, exp, hunger in LESSONS.values():
        lines.append(f"{title}: опыт +{exp}, сытость {hunger:+}")
    await callback.message.answer("\n".join(lines), reply_markup=care_kb(), parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data.startswith("ch:"))
async def care(callback: CallbackQuery):
    lesson = LESSONS.get(callback.data[3:])
    u = await user(callback.from_user.id)
    if not lesson or not u or not u.get("child_name") or u.get("child_grown"):
        return await callback.answer("Растить некого", show_alert=True)
    _, price, exp, hunger = lesson
    if hunger < 0 and (u.get("child_hunger") or 0) < -hunger:
        return await callback.answer("Ребёнок голоден, сначала покорми", show_alert=True)
    if price and not await take_gold(callback.from_user.id, price):
        return await callback.answer("Мало золота!", show_alert=True)
    await callback.answer(await raise_child(callback.from_user.id, exp, hunger), show_alert=True)


# ====================== ДЕТДОМ ======================

@router.callback_query(F.data == "orphanage")
async def orphanage(callback: CallbackQuery):
    u = await user(callback.from_user.id)
    if not u:
        return await callback.answer("Сначала /start", show_alert=True)
    if u.get("child_name"):
        return await callback.answer("У тебя уже есть ребёнок", show_alert=True)
    rows = [[(orphan, f"adopt:{ORPHANS.index(orphan)}")] for orphan in random.sample(ORPHANS, 4)]
    await callback.message.answer(
        f"🏚 <b>Детдом Убежища</b>\n\nОформление: {ADOPT_PRICE}💰\n"
        f"Налог: {CHILD_TAX}💰 в сутки, пока ребёнок не вырастет (с рук или со счёта).\n"
        f"Не платишь {TAX_GRACE} суток — ребёнка забирают обратно.\n\nКого берёшь?",
        reply_markup=kb(*rows), parse_mode="HTML",
    )
    await callback.answer()


async def adopt_child(user_id: int, child: str, now: float) -> str | None:
    """Усыновление. Возвращает текст ошибки."""
    u = await user(user_id)
    if not u:
        return "Сначала /start"
    if u.get("child_name"):
        return "У тебя уже есть ребёнок"
    if not await take_gold(user_id, ADOPT_PRICE):
        return "Мало золота!"
    partner = await user(u["partner_id"]) if u.get("partner_id") else None
    shared = partner is not None and not partner.get("child_name")
    ids = [user_id, partner["user_id"]] if shared else [user_id]
    async with aiosqlite.connect(DB_NAME) as db:
        for uid in ids:
            await db.execute("UPDATE users SET child_name=?, child_age=0, child_hunger=100, child_exp=0, "
                             "child_grown=0, child_solo=?, child_tax_at=? WHERE user_id=?",
                             (child, int(not shared), now if uid == user_id else None, uid))
        await db.commit()
    return None


@router.callback_query(F.data.startswith("adopt:"))
async def adopt(callback: CallbackQuery, bot: Bot):
    child = ORPHANS[int(callback.data[6:])].split(" — ")[0]
    error = await adopt_child(callback.from_user.id, child, time.time())
    if error:
        return await callback.answer(error, show_alert=True)
    await callback.message.edit_text(
        f"🏠 Теперь {child} живёт у тебя. Налог {CHILD_TAX}💰 в сутки.", reply_markup=kb([("🧸 Растить", "care")]))
    u = await user(callback.from_user.id)
    for uid in await parents(u):
        if uid != callback.from_user.id:
            try:
                await bot.send_message(uid, f"👶 {u.get('name')} берёт из детдома ребёнка: {child}.")
            except TelegramAPIError:
                pass
    await callback.answer()


async def collect_taxes(bot: Bot, now: float):
    """Раз в сутки списывает налог; за долгий долг ребёнка забирают."""
    async with aiosqlite.connect(DB_NAME) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM users WHERE child_tax_at <= ? AND child_name IS NOT NULL "
            "AND COALESCE(child_grown,0)=0", (now - DAY,)
        ) as cur:
            due = [dict(r) for r in await cur.fetchall()]
    for u in due:
        uid = u["user_id"]
        days = int((now - u["child_tax_at"]) // DAY)
        owed = days * CHILD_TAX
        async with aiosqlite.connect(DB_NAME) as db:
            cur = await db.execute(
                "UPDATE users SET gold=COALESCE(gold,0)-MIN(COALESCE(gold,0), ?), "
                "bank=COALESCE(bank,0)-(?-MIN(COALESCE(gold,0), ?)), child_tax_at=child_tax_at+? "
                "WHERE user_id=? AND child_tax_at=? AND COALESCE(gold,0)+COALESCE(bank,0)>=?",
                (owed, owed, owed, days * DAY, uid, u["child_tax_at"], owed),
            )
            await db.commit()
            paid = cur.rowcount == 1
        if paid:
            text = f"🧾 Налог за ребёнка {u['child_name']}: -{owed}💰"
        elif days >= TAX_GRACE:
            ids = await parents(u)
            async with aiosqlite.connect(DB_NAME) as db:
                for parent in ids:
                    await db.execute("UPDATE users SET child_name=NULL, child_age=0, child_hunger=100, child_exp=0, "
                                     "child_solo=0, child_tax_at=NULL WHERE user_id=?", (parent,))
                await db.commit()
            text = f"🏚 {u['child_name']} возвращается в детдом: налог не платили {TAX_GRACE} суток."
        else:
            continue
        try:
            await bot.send_message(uid, text)
        except TelegramAPIError:
            pass


# ====================== ОБСТАНОВКА ======================

async def owned(user_id: int) -> dict[str, float]:
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT item_id, used_at FROM home_items WHERE user_id=?", (user_id,)) as cur:
            return {item: used for item, used in await cur.fetchall() if item in ITEMS}


def wait_text(seconds: float) -> str:
    minutes = int(seconds // 60) + 1
    hours, rest = divmod(minutes, 60)
    return (f"{hours}ч {rest}м" if rest else f"{hours}ч") if hours else f"{rest}м"


async def room_view(user_id: int, now: float):
    mine = await owned(user_id)
    lines = ["🛋 <b>Твоя комната</b>\n"]
    rows = []
    if not mine:
        lines.append("Пусто: голые стены.")
    for key, used in mine.items():
        title, _, _, action, pause, gives = ITEMS[key]
        left = used + pause - now
        lines.append(f"{title} — {gives} · " + (f"через {wait_text(left)}" if left > 0 else "готово"))
        if left <= 0:
            rows.append([(f"{title.split()[0]} {action}", f"hm:use:{key}")])
    rows.append([("🛍 Мебельный магазин", "hm:shop")])
    return "\n".join(lines), kb(*rows)


async def shop_view(user_id: int):
    mine, u = await owned(user_id), await user(user_id)
    level = u.get("house_level") or 0
    lines = [f"🛍 <b>Мебель и техника</b>\n💰 На руках: {u.get('gold') or 0}\n"]
    rows = []
    for key, (title, price, need, _, pause, gives) in ITEMS.items():
        mark = "✅" if key in mine else f"🔒 дом {need} ур." if level < need else f"{price}💰"
        lines.append(f"{title} — {mark}\n     {gives}, раз в {wait_text(pause - 60)}")
        if key in mine:
            rows.append([(f"Продать {title} за {price // 2}💰", f"hm:sell:{key}")])
        elif level >= need:
            rows.append([(f"Купить {title} — {price}💰", f"hm:buy:{key}")])
    rows.append([("⬅️ В комнату", "hm:room")])
    return "\n".join(lines), kb(*rows)


async def use_item(user_id: int, key: str, now: float) -> str:
    """Действие с вещью. Возвращает, что произошло."""
    title, _, _, _, pause, _ = ITEMS[key]
    u = await user(user_id)
    if key == "console" and (not u.get("child_name") or u.get("child_grown")):
        return "Играть не с кем: нужен маленький ребёнок"
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute("UPDATE home_items SET used_at=? WHERE user_id=? AND item_id=? AND used_at<=?",
                               (now, user_id, key, now - pause))
        await db.commit()
    if cur.rowcount != 1:
        return "Ещё рано или этой вещи нет"

    async def restore(hp: int = 0, energy: int = 0):
        async with aiosqlite.connect(DB_NAME) as db:
            # MAX: не срезаем то, что уже выше максимума
            await db.execute("UPDATE users SET hp=MAX(hp, MIN(max_hp, hp+?)), "
                             "energy=MAX(energy, MIN(max_energy, energy+?)) WHERE user_id=?", (hp, energy, user_id))
            await db.commit()

    if key == "sofa":
        await restore(hp=50, energy=15)
        return "Отдохнул: +15⚡ +50 HP"
    if key == "bed":
        await restore(hp=10**9)
        return "Выспался: HP полностью"
    if key == "tv":
        await restore(energy=25)
        show = random.choice(["новости Пустоши", "концерт из бункера", "матч по радбол-лиге", "старый боевик"])
        return f"Посмотрел {show}: +25⚡"
    if key == "fridge":
        await restore(hp=150)
        fed = await raise_child(user_id, 0, 100)
        return "Перекусил: +150 HP" + (", ребёнок сыт" if fed else "")
    if key == "aquarium":
        found = random.randint(1, 3)
        async with aiosqlite.connect(DB_NAME) as db:
            await db.execute("UPDATE users SET crystals=COALESCE(crystals,0)+? WHERE user_id=?", (found, user_id))
            await db.commit()
        return f"Рыбки нашли на дне {found}💎"
    if key == "computer":
        earned = random.randint(200, 500)
        await give_gold(user_id, earned)
        return f"Поработал за компьютером: +{earned}💰"
    return await raise_child(user_id, 30, 0)


@router.callback_query(F.data.startswith("hm:"))
async def home_action(callback: CallbackQuery):
    uid = callback.from_user.id
    _, action, *rest = callback.data.split(":")
    u = await user(uid)
    if not u or not u.get("house_level"):
        return await callback.answer("Сначала купи дом: хватит и палатки", show_alert=True)
    key = rest[0] if rest else None
    if key and key not in ITEMS:
        return await callback.answer("Такой вещи нет")
    note = None
    if action == "buy":
        _, price, need, *_ = ITEMS[key]
        if key in await owned(uid):
            return await callback.answer("Уже есть")
        if u["house_level"] < need:
            return await callback.answer(f"Нужен дом {need} уровня", show_alert=True)
        if not await take_gold(uid, price):
            return await callback.answer("Мало золота!", show_alert=True)
        async with aiosqlite.connect(DB_NAME) as db:
            await db.execute("INSERT OR IGNORE INTO home_items (user_id, item_id) VALUES (?, ?)", (uid, key))
            await db.commit()
        note = f"Куплено: {ITEMS[key][0]}"
    elif action == "sell":
        async with aiosqlite.connect(DB_NAME) as db:
            cur = await db.execute("DELETE FROM home_items WHERE user_id=? AND item_id=?", (uid, key))
            await db.commit()
        if cur.rowcount != 1:
            return await callback.answer("Этой вещи уже нет")
        await give_gold(uid, ITEMS[key][1] // 2)
        note = f"Продано за {ITEMS[key][1] // 2}💰"
    elif action == "use":
        note = await use_item(uid, key, time.time())

    text, markup = await (shop_view(uid) if action in ("shop", "buy", "sell") else room_view(uid, time.time()))
    if action in ("room", "shop") and callback.message.text and callback.message.text.startswith("🏠"):
        await callback.message.answer(text, reply_markup=markup, parse_mode="HTML")
    else:
        try:
            await callback.message.edit_text(text, reply_markup=markup, parse_mode="HTML")
        except TelegramAPIError:
            pass
    await callback.answer(note, show_alert=bool(note))
