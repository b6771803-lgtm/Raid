"""Дом (мебель и техника), дети, детдом и налоги."""
import random
import time
from html import escape

import aiosqlite
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery

import board
import cards
from economy import DB_NAME, give_gold, kb, take_gold

CHILD_COOLDOWN = 30 * 60          # между попытками завести ребёнка
MAX_CHILDREN = 5
ADOPT_PRICE = 500
CHILD_TAX = 150                   # в сутки за приёмного младше GROWN_AGE
TAX_GRACE = 3                     # суток долга до возврата в детдом
DAY = 86_400
GROWN_AGE = 12                    # с этого возраста родители получают бонус
ADULT_AGE = 18                    # с этого возраста выбирают профессию
MAX_AGE = 30

# id: (название, цена, уровень дома, кнопка действия, пауза в секундах, что даёт)
ITEMS = {
    "sofa": ("🛋 Диван", 800, 1, "Полежать на диване", 1800, "+15⚡ и +50 HP"),
    "bed": ("🛏 Кровать", 1000, 1, "Поспать", 7200, "HP полностью"),
    "tv": ("📺 Телевизор", 1500, 1, "Смотреть телевизор", 3600, "+25⚡"),
    "fridge": ("🧊 Холодильник", 2500, 1, "Перекусить", 3600, "+150 HP, ребёнок сыт"),
    "aquarium": ("🐠 Аквариум", 3000, 2, "Покормить рыбок", 43200, "1–3💎"),
    "computer": ("💻 Компьютер", 4000, 2, "Поработать за компьютером", 10800, "200–500💰"),
    "console": ("🎮 Приставка", 6000, 3, "Поиграть с детьми", 3600, "+30 опыта младшему"),
    "stove": ("🍳 Плита", 2000, 2, "Приготовить ужин", 14400, "HP +250, все дети сыты"),
    "books": ("📚 Книжная полка", 3500, 2, "Почитать детям", 7200, "+20 опыта каждому ребёнку"),
    "gym": ("🏋️ Тренажёр", 9000, 4, "Потренироваться", 14400, "+40⚡"),
}

# id: (кнопка, цена, опыт, сытость, с какого возраста, до какого)
LESSONS = {
    "soup": ("🍲 Суп", 50, 0, 40, 0, MAX_AGE),
    "feast": ("🍕 Пицца", 120, 5, 100, 0, MAX_AGE),
    "walk": ("🌳 Прогулка", 0, 8, -5, 0, 11),
    "toys": ("🧩 Развивашки", 100, 20, -10, 0, 6),
    "school": ("🏫 Школа", 400, 45, -15, 7, 17),
    "sport": ("⚽ Секция", 150, 25, -20, 5, 17),
    "tutor": ("👨‍🏫 Репетитор", 1200, 90, -20, 12, 17),
    "hunt": ("🏹 Вылазка с отцом", 0, 30, -30, 12, MAX_AGE),
    "courses": ("🎓 Курсы", 2000, 70, -15, 18, MAX_AGE),
    "intern": ("🛠 Стажировка", 6000, 160, -25, 18, MAX_AGE),
}

# id: (название, золота в час за каждый год после 17, подарок при сборе)
PROFESSIONS = {
    "engineer": ("🔧 Инженер", 16, None),
    "doctor": ("🩺 Врач", 11, "stimpack"),
    "hunter": ("🏹 Охотник", 11, "energy_drink"),
    "trader": ("💼 Торговец", 19, None),
}

# Кто сейчас в детдоме: имя и характер
ORPHANS = ["Тоша — тихий", "Лиза — упрямая", "Гриша — изобретатель", "Яна — певунья",
           "Боря — боец", "Нюта — мечтательница", "Федя — хитрец", "Зоя — отличница",
           "Матвей — молчун", "Уля — хохотушка", "Ярик — непоседа", "Варя — умница"]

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
    # parent1 платит налог за приёмного; parent2 есть у общих детей
    await db.execute("""
        CREATE TABLE IF NOT EXISTS children (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            parent1 INTEGER NOT NULL,
            parent2 INTEGER,
            name TEXT,
            age INTEGER DEFAULT 0,
            exp INTEGER DEFAULT 0,
            hunger INTEGER DEFAULT 100,
            tax_at REAL,
            job TEXT,
            paid_at REAL
        )
    """)
    for column in ("child_solo INTEGER DEFAULT 0", "child_tax_at REAL"):
        try:
            await db.execute(f"ALTER TABLE users ADD COLUMN {column}")
        except aiosqlite.OperationalError:
            pass  # колонка уже есть
    await _migrate(db)
    await db.commit()


async def _migrate(db):
    """Переносит единственного ребёнка из users в таблицу children. child_grown остаётся счётчиком бонусов."""
    async with db.execute("SELECT user_id, partner_id, child_name, child_age, child_exp, child_hunger, "
                          "child_solo, child_tax_at FROM users WHERE child_name IS NOT NULL "
                          "ORDER BY child_tax_at IS NULL, user_id") as cur:
        rows = [tuple(r) for r in await cur.fetchall()]
    by_id = {r[0]: r for r in rows}
    done = set()
    for uid, partner, name, age, exp, hunger, solo, tax_at in rows:
        if uid in done:
            continue
        other = by_id.get(partner)
        shared = bool(other and other[2] == name and not solo and not other[6])
        done.add(uid)
        if shared:
            done.add(partner)
        await db.execute(
            "INSERT INTO children (parent1, parent2, name, age, exp, hunger, tax_at) VALUES (?,?,?,?,?,?,?)",
            (uid, partner if shared else None, name, age or 0, exp or 0, 100 if hunger is None else hunger, tax_at),
        )
    await db.execute("UPDATE users SET child_name=NULL, child_tax_at=NULL WHERE child_name IS NOT NULL")


async def user(user_id: int) -> dict | None:
    async with aiosqlite.connect(DB_NAME) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM users WHERE user_id=?", (user_id,)) as cur:
            row = await cur.fetchone()
    return dict(row) if row else None


async def _children(where: str, args: tuple) -> list[dict]:
    async with aiosqlite.connect(DB_NAME) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(f"SELECT * FROM children WHERE {where} ORDER BY id", args) as cur:
            return [dict(r) for r in await cur.fetchall()]


async def children(user_id: int) -> list[dict]:
    return await _children("parent1=? OR parent2=?", (user_id, user_id))


async def child_of(user_id: int, child_id: int) -> dict | None:
    rows = await _children("id=? AND (parent1=? OR parent2=?)", (child_id, user_id, user_id))
    return rows[0] if rows else None


async def young(user_id: int) -> list[dict]:
    return [k for k in await children(user_id) if k["age"] < ADULT_AGE]


def parents(kid: dict) -> list[int]:
    return [p for p in (kid["parent1"], kid["parent2"]) if p]


async def add_child(user_id: int, partner_id: int | None, name: str, tax_at: float | None = None) -> int:
    """Новый ребёнок. Общий, если у партнёра есть свободное место."""
    if partner_id and len(await children(partner_id)) >= MAX_CHILDREN:
        partner_id = None
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute("INSERT INTO children (parent1, parent2, name, tax_at) VALUES (?,?,?,?)",
                               (user_id, partner_id, name, tax_at))
        await db.commit()
        return cur.lastrowid


async def divorce(user_id: int, partner_id: int):
    """Общие дети младше GROWN_AGE пропадают у обоих, остальные остаются."""
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("DELETE FROM children WHERE age<? AND ((parent1=? AND parent2=?) OR (parent1=? AND parent2=?))",
                         (GROWN_AGE, user_id, partner_id, partner_id, user_id))
        await db.commit()


def stage(age: int) -> str:
    for limit, title in ((3, "👶 малыш"), (7, "🧒 дошкольник"), (GROWN_AGE, "🎒 школьник"), (ADULT_AGE, "🧑 подросток")):
        if age < limit:
            return title
    return "🧔 взрослый"


async def raise_child(user_id: int, child_id: int, exp: int, hunger: int) -> str | None:
    """Меняет опыт и сытость ребёнка. Возвращает, что получилось."""
    kid = await child_of(user_id, child_id)
    if not kid:
        return None
    full = max(0, min(100, kid["hunger"] + hunger))
    years, rest = divmod(kid["exp"] + exp, 100)
    age = min(MAX_AGE, kid["age"] + years)
    if age == MAX_AGE:
        rest = 0
    grew = kid["age"] < GROWN_AGE <= age
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute("UPDATE children SET exp=?, age=?, hunger=?, tax_at=CASE WHEN ?>=? THEN NULL "
                               "ELSE tax_at END WHERE id=? AND age=? AND exp=?",
                               (rest, age, full, age, GROWN_AGE, child_id, kid["age"], kid["exp"]))
        if cur.rowcount == 1 and grew:
            for uid in parents(kid):
                await db.execute("UPDATE users SET child_grown=COALESCE(child_grown,0)+1, "
                                 "attack=COALESCE(attack,16)+20, max_hp=COALESCE(max_hp,130)+50, "
                                 "hp=COALESCE(hp,0)+50 WHERE user_id=?", (uid,))
        await db.commit()
    if grew:
        return f"🎉 {kid['name']}: {age} лет, подрос! Родителям +20 атаки и +50 HP."
    if kid["age"] < ADULT_AGE <= age:
        return f"🎓 {kid['name']} взрослый! Открой карточку и выбери профессию."
    return f"{kid['name']}: {age} лет, опыт {rest}/100, сытость {full}/100"


async def feed_all(user_id: int) -> bool:
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute("UPDATE children SET hunger=100 WHERE parent1=? OR parent2=?", (user_id, user_id))
        await db.commit()
        return cur.rowcount > 0


# ====================== КАРТОЧКИ ДЕТЕЙ ======================

def child_income(kid: dict, now: float) -> int:
    if not kid["job"]:
        return 0
    rate = PROFESSIONS[kid["job"]][1] * (kid["age"] - ADULT_AGE + 1)
    return int(rate * max(0, now - (kid["paid_at"] or now)) / 3600)


async def list_view(user_id: int):
    kids = await children(user_id)
    lines = [f"👨‍👩‍👧 <b>Твои дети</b> ({len(kids)}/{MAX_CHILDREN})\n"]
    rows = []
    for kid in kids:
        job = f", {PROFESSIONS[kid['job']][0]}" if kid["job"] else ""
        lines.append(f"<b>{escape(kid['name'])}</b> — {kid['age']} лет, {stage(kid['age'])}{job}")
        rows.append([(f"{kid['name']} · {kid['age']} лет", f"kid:{kid['id']}")])
    if not kids:
        lines.append("Пока никого.")
    if len(kids) < MAX_CHILDREN:
        rows.append([("🏚 Детдом", "orphanage")])
    return "\n".join(lines), kb(*rows)


def card_view(kid: dict, now: float):
    age = kid["age"]
    full = round(kid["hunger"] / 10)
    lines = [f"<b>{escape(kid['name'])}</b> — {age} лет, {stage(age)}",
             f"📈 Опыт: {kid['exp']}/100 до следующего года" if age < MAX_AGE else "📈 Вырос полностью",
             f"🍽 Сытость: {'🟩' * full}{'⬜' * (10 - full)}"]
    if kid["tax_at"]:
        lines.append(f"🧾 Приёмный: налог {CHILD_TAX}💰 в сутки до {GROWN_AGE} лет")
    if age < GROWN_AGE:
        lines.append(f"🎁 В {GROWN_AGE} лет даст +20 атаки и +50 HP")
    rows = []
    if kid["job"]:
        title, rate, gift = PROFESSIONS[kid["job"]]
        lines.append(f"{title}: {rate * (age - ADULT_AGE + 1)}💰/час" + (" и подарки" if gift else ""))
        earned = child_income(kid, now)
        if earned:
            rows.append([(f"💰 Забрать зарплату {earned}", f"kg:{kid['id']}")])
    elif age >= ADULT_AGE:
        lines.append("\nВыбери профессию:")
        rows += [[(f"{t} · {r}💰/час за год", f"kp:{kid['id']}:{key}")] for key, (t, r, _) in PROFESSIONS.items()]
    buttons = [(f"{title} {price}💰" if price else title, f"kc:{kid['id']}:{key}")
               for key, (title, price, _, _, low, high) in LESSONS.items() if low <= age <= high]
    rows += [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows.append([("⬅️ Все дети", "kids")])
    return "\n".join(lines), kb(*rows)


async def _edit(callback: CallbackQuery, view, new: bool = False):
    await board.card(callback, view[0], view[1], new=new)


@router.callback_query(F.data.in_({"kids", "care", "feed_child", "train_child"}))
async def kids_list(callback: CallbackQuery):
    text = callback.message.text or ""
    await _edit(callback, await list_view(callback.from_user.id), new=not text.startswith("<") and "Семья" in text[:12])
    await callback.answer()


@router.callback_query(F.data.startswith("kid:"))
async def kid_card(callback: CallbackQuery):
    kid = await child_of(callback.from_user.id, int(callback.data[4:]))
    if not kid:
        return await callback.answer("Этого ребёнка с тобой нет", show_alert=True)
    await _edit(callback, card_view(kid, time.time()))
    await callback.answer()


@router.callback_query(F.data.startswith("kc:"))
async def lesson_action(callback: CallbackQuery):
    _, raw_id, key = callback.data.split(":")
    uid = callback.from_user.id
    kid = await child_of(uid, int(raw_id))
    lesson = LESSONS.get(key)
    if not kid or not lesson:
        return await callback.answer("Этого ребёнка с тобой нет", show_alert=True)
    _, price, exp, hunger, low, high = lesson
    if not low <= kid["age"] <= high:
        return await callback.answer("Не по возрасту", show_alert=True)
    if hunger < 0 and kid["hunger"] < -hunger:
        return await callback.answer("Ребёнок голоден, сначала покорми", show_alert=True)
    if price and not await take_gold(uid, price):
        return await callback.answer("Мало золота!", show_alert=True)
    note = await raise_child(uid, kid["id"], exp, hunger)
    await _edit(callback, card_view(await child_of(uid, kid["id"]), time.time()))
    await callback.answer(note, show_alert=True)


@router.callback_query(F.data.startswith("kp:"))
async def choose_profession(callback: CallbackQuery):
    _, raw_id, job = callback.data.split(":")
    uid = callback.from_user.id
    kid = await child_of(uid, int(raw_id))
    if not kid or job not in PROFESSIONS or kid["job"] or kid["age"] < ADULT_AGE:
        return await callback.answer("Сейчас нельзя", show_alert=True)
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("UPDATE children SET job=?, paid_at=? WHERE id=? AND job IS NULL",
                         (job, time.time(), kid["id"]))
        await db.commit()
    await _edit(callback, card_view(await child_of(uid, kid["id"]), time.time()))
    await callback.answer(f"{kid['name']} теперь {PROFESSIONS[job][0]}")


@router.callback_query(F.data.startswith("kg:"))
async def child_salary(callback: CallbackQuery):
    uid = callback.from_user.id
    kid = await child_of(uid, int(callback.data[3:]))
    now = time.time()
    earned = child_income(kid, now) if kid else 0
    if not earned:
        return await callback.answer("Пока нечего забирать")
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute("UPDATE children SET paid_at=? WHERE id=? AND paid_at=?", (now, kid["id"], kid["paid_at"]))
        if cur.rowcount != 1:
            return await callback.answer("Уже забрали")
        await db.execute("UPDATE users SET gold=COALESCE(gold,0)+? WHERE user_id=?", (earned, uid))
        gift = PROFESSIONS[kid["job"]][2]
        # Подарок — не чаще раза в сутки работы
        got = gift and now - kid["paid_at"] >= DAY
        if got:
            await db.execute("INSERT INTO inventory (user_id, item_id, quantity) VALUES (?, ?, 1) "
                             "ON CONFLICT(user_id, item_id) DO UPDATE SET quantity=quantity+1", (uid, gift))
        await db.commit()
    await _edit(callback, card_view(await child_of(uid, kid["id"]), now))
    await callback.answer(f"+{earned}💰" + (" и подарок в инвентарь" if got else ""), show_alert=True)


# ====================== ДЕТДОМ ======================

@router.callback_query(F.data == "orphanage")
async def orphanage(callback: CallbackQuery):
    u = await user(callback.from_user.id)
    if not u:
        return await callback.answer("Сначала /start", show_alert=True)
    kids = await children(callback.from_user.id)
    if len(kids) >= MAX_CHILDREN:
        return await callback.answer(f"Больше {MAX_CHILDREN} детей не потянуть", show_alert=True)
    free = [o for o in ORPHANS if o.split(" — ")[0] not in {k["name"] for k in kids}]
    rows = [[(orphan, f"adopt:{ORPHANS.index(orphan)}")] for orphan in random.sample(free, 4)]
    await callback.message.answer(
        f"🏚 <b>Детдом Убежища</b>\n\nОформление: {ADOPT_PRICE}💰\n"
        f"Налог: {CHILD_TAX}💰 в сутки до {GROWN_AGE} лет (с рук или со счёта).\n"
        f"Не платишь {TAX_GRACE} суток — ребёнка забирают обратно.\n\nКого берёшь?",
        reply_markup=kb(*rows), parse_mode="HTML",
    )
    await callback.answer()


async def adopt_child(user_id: int, child: str, now: float) -> str | None:
    """Усыновление. Возвращает текст ошибки."""
    u = await user(user_id)
    if not u:
        return "Сначала /start"
    kids = await children(user_id)
    if len(kids) >= MAX_CHILDREN:
        return f"Больше {MAX_CHILDREN} детей не потянуть"
    if child in {k["name"] for k in kids}:
        return "Этот ребёнок уже у тебя"
    if not await take_gold(user_id, ADOPT_PRICE):
        return "Мало золота!"
    await add_child(user_id, u.get("partner_id"), child, tax_at=now)
    return None


@router.callback_query(F.data.startswith("adopt:"))
async def adopt(callback: CallbackQuery, bot: Bot):
    child = ORPHANS[int(callback.data[6:])].split(" — ")[0]
    uid = callback.from_user.id
    error = await adopt_child(uid, child, time.time())
    if error:
        return await callback.answer(error, show_alert=True)
    await callback.message.edit_text(
        f"🏠 Теперь {child} живёт у тебя. Налог {CHILD_TAX}💰 в сутки.", reply_markup=kb([("👨‍👩‍👧 Дети", "kids")]))
    u = await user(uid)
    kid = (await children(uid))[-1]
    for parent in parents(kid):
        if parent != uid:
            try:
                await bot.send_message(parent, f"👶 {u.get('name')} берёт из детдома ребёнка: {child}.")
            except TelegramAPIError:
                pass
    await callback.answer()


async def collect_taxes(bot: Bot, now: float):
    """Раз в сутки списывает налог; за долгий долг ребёнка забирают."""
    for kid in await _children("tax_at <= ? AND age < ?", (now - DAY, GROWN_AGE)):
        uid = kid["parent1"]
        days = int((now - kid["tax_at"]) // DAY)
        owed = days * CHILD_TAX
        async with aiosqlite.connect(DB_NAME) as db:
            cur = await db.execute(
                "UPDATE users SET gold=COALESCE(gold,0)-MIN(COALESCE(gold,0), ?), "
                "bank=COALESCE(bank,0)-(?-MIN(COALESCE(gold,0), ?)) "
                "WHERE user_id=? AND COALESCE(gold,0)+COALESCE(bank,0)>=?",
                (owed, owed, owed, uid, owed),
            )
            paid = cur.rowcount == 1
            if paid:
                await db.execute("UPDATE children SET tax_at=tax_at+? WHERE id=?", (days * DAY, kid["id"]))
            elif days >= TAX_GRACE:
                await db.execute("DELETE FROM children WHERE id=?", (kid["id"],))
            await db.commit()
        if paid:
            text = f"🧾 Налог за ребёнка {kid['name']}: -{owed}💰"
        elif days >= TAX_GRACE:
            text = f"🏚 {kid['name']} возвращается в детдом: налог не платили {TAX_GRACE} суток."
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
    if key in ("console", "books") and not await young(user_id):
        return "Не с кем: нужен ребёнок младше 18"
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
        fed = await feed_all(user_id)
        return "Перекусил: +150 HP" + (", дети сыты" if fed else "")
    if key == "stove":
        await restore(hp=250)
        fed = await feed_all(user_id)
        return "Приготовил ужин: +250 HP" + (", дети сыты" if fed else "")
    if key == "gym":
        await restore(energy=40)
        return "Потренировался: +40⚡"
    if key == "books":
        notes = [await raise_child(user_id, kid["id"], 20, 0) for kid in await young(user_id)]
        return "Почитал детям.\n" + "\n".join(notes)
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
    youngest = min(await young(user_id), key=lambda k: (k["age"], k["exp"]))
    return await raise_child(user_id, youngest["id"], 30, 0)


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

    if action in ("shop", "buy", "sell"):
        text, markup = await shop_view(uid)
        image = None
    else:
        text, markup = await room_view(uid, time.time())
        image = cards.room(await owned(uid), u["house_level"])
    await board.card(callback, text, markup, image, new=bool(
        action in ("room", "shop") and callback.message.text and callback.message.text.startswith("🏠")))
    await callback.answer(note, show_alert=bool(note))
