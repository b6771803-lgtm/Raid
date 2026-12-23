"""Работы: смены с выбором в нештатной ситуации, опыт и звания в каждой профессии."""
import random
import time

import aiosqlite
from aiogram import F, Router
from aiogram.types import CallbackQuery, Message

import board
from economy import DB_NAME, kb

WORK_BUTTON = "🔨 Работа"
SHIFT_COOLDOWN = 20 * 60
# звание: (сколько опыта нужно, множитель оплаты)
RANKS = [(0, 1.0), (50, 1.25), (150, 1.6), (350, 2.0), (700, 2.6)]

# id: значок, название, мин. уровень, энергия, оплата от и до, описание, звания,
#     ситуации (что случилось, спокойный вариант, рискованный вариант)
JOBS = {
    "courier": ("📦", "Курьер", 1, 8, 60, 100, "Носишь посылки между отсеками Убежища.",
                ("Новичок", "Пешеход", "Велокурьер", "Мотокурьер", "Начальник доставки"), [
                    ("Короткий путь идёт через затопленный тоннель.", "Обойти по верху", "Идти вброд"),
                    ("Посылка тикает.", "Отнести охране", "Доставить как есть"),
                    ("Клиента нет дома.", "Подождать", "Оставить у соседа")]),
    "cleaner": ("🧹", "Дезактиватор", 1, 10, 75, 115, "Отмываешь коридоры от радиоактивной пыли.",
                ("Стажёр", "Уборщик", "Химик", "Бригадир", "Санитарный инспектор"), [
                    ("В углу светится зелёная лужа.", "Засыпать песком", "Собрать голыми руками"),
                    ("Фильтр в маске забился.", "Сходить за новым", "Задержать дыхание"),
                    ("Под шкафом чей-то кошелёк.", "Сдать на пост", "Поискать хозяина за награду")]),
    "cook": ("🍳", "Повар", 3, 12, 110, 160, "Кормишь три сотни голодных ртов.",
             ("Посудомойка", "Поварёнок", "Повар", "Су-шеф", "Шеф-повар"), [
                 ("Грибы выглядят подозрительно.", "Выкинуть", "Пустить в суп"),
                 ("Комендант требует особое блюдо.", "Подать проверенное", "Удивить новинкой"),
                 ("Кончается соль.", "Занять у склада", "Заменить морской из запасов")]),
    "miner": ("⛏", "Шахтёр", 5, 16, 160, 260, "Роешь новые тоннели.",
              ("Подсобник", "Проходчик", "Взрывник", "Мастер участка", "Горный инженер"), [
                  ("Свод потрескивает.", "Поставить крепь", "Добить жилу"),
                  ("Нашлась старая дверь.", "Доложить начальству", "Вскрыть самому"),
                  ("Пахнет газом.", "Уйти и проветрить", "Работать дальше")]),
    "guard": ("💂", "Охранник", 8, 16, 220, 320, "Стоишь на воротах с автоматом.",
              ("Караульный", "Постовой", "Сержант", "Лейтенант", "Начальник охраны"), [
                  ("Торговец без пропуска предлагает подарок.", "Не пускать", "Взять и пустить"),
                  ("Шорох за периметром.", "Поднять тревогу", "Проверить одному"),
                  ("Напарник уснул.", "Разбудить", "Отстоять за двоих")]),
    "mechanic": ("🔧", "Механик", 12, 18, 320, 460, "Чинишь генераторы и вездеходы.",
                 ("Ученик", "Слесарь", "Механик", "Мастер", "Главный инженер"), [
                     ("Генератор искрит.", "Отключить питание", "Чинить на ходу"),
                     ("Нет нужной детали.", "Заказать", "Выточить самому"),
                     ("Клиент торопит.", "Сделать как положено", "Обойти предохранитель")]),
    "doctor": ("🩺", "Врач", 18, 20, 480, 700, "Дежуришь в медблоке.",
               ("Санитар", "Фельдшер", "Врач", "Хирург", "Главврач"), [
                   ("Пациент с неизвестной сыпью.", "Изолировать", "Испытать новое лекарство"),
                   ("Ночью привезли раненого рейдера.", "Звать коллегу", "Оперировать самому"),
                   ("Заканчиваются бинты.", "Экономить", "Сделать вылазку в старую аптеку")]),
    "scientist": ("🔬", "Учёный", 25, 24, 750, 1100, "Исследуешь довоенные технологии.",
                  ("Лаборант", "Аспирант", "Научный сотрудник", "Профессор", "Академик"), [
                      ("Прибор показывает невозможное.", "Перепроверить", "Увеличить мощность"),
                      ("Образец начал шевелиться.", "Заморозить", "Изучить живым"),
                      ("Нашёлся зашифрованный диск.", "Отдать в архив", "Взломать самому")]),
    "pilot": ("✈️", "Пилот", 35, 28, 1200, 1700, "Возишь грузы над пустошью.",
              ("Стрелок", "Штурман", "Пилот", "Капитан", "Командир эскадрильи"), [
                  ("Впереди пылевая буря.", "Облететь", "Лететь напрямик"),
                  ("Барахлит двигатель.", "Сесть и осмотреть", "Дотянуть до базы"),
                  ("Внизу сигнал бедствия.", "Передать координаты", "Садиться и спасать")]),
}

router = Router()
# Заполняется из bot.py: regenerate, add_exp
game = {}


async def init_work(db: aiosqlite.Connection):
    await db.execute("CREATE TABLE IF NOT EXISTS work_state (user_id INTEGER PRIMARY KEY, job TEXT, "
                     "last_shift REAL DEFAULT 0, situation INTEGER)")
    await db.execute("CREATE TABLE IF NOT EXISTS job_skill (user_id INTEGER, job TEXT, xp INTEGER DEFAULT 0, "
                     "shifts INTEGER DEFAULT 0, earned INTEGER DEFAULT 0, PRIMARY KEY (user_id, job))")
    await db.commit()


def rank(xp: int) -> int:
    return max(i for i, (need, _) in enumerate(RANKS) if xp >= need)


async def _one(sql: str, args: tuple) -> dict | None:
    async with aiosqlite.connect(DB_NAME) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(sql, args) as cur:
            row = await cur.fetchone()
    return dict(row) if row else None


async def user(uid: int):
    return await _one("SELECT * FROM users WHERE user_id=?", (uid,))


async def state_of(uid: int) -> dict:
    return await _one("SELECT * FROM work_state WHERE user_id=?", (uid,)) or \
        {"job": None, "last_shift": 0, "situation": None}


async def skill(uid: int, job: str) -> dict:
    return await _one("SELECT * FROM job_skill WHERE user_id=? AND job=?", (uid, job)) or \
        {"xp": 0, "shifts": 0, "earned": 0}


def pay_range(job: str, level_rank: int) -> tuple[int, int]:
    low, high = JOBS[job][4], JOBS[job][5]
    return int(low * RANKS[level_rank][1]), int(high * RANKS[level_rank][1])


async def list_view(uid: int):
    u, current = await user(uid), (await state_of(uid))["job"]
    lines = ["🔨 <b>Биржа труда</b>",
             f"Уровень {u['level']} · ⚡ {u['energy']}\n"]
    rows = []
    for key, (emoji, title, level, energy, *_) in JOBS.items():
        r = rank((await skill(uid, key))["xp"])
        low, high = pay_range(key, r)
        mark = "✅" if key == current else "▫️" if u["level"] >= level else "🔒"
        lines.append(f"{mark} {emoji} <b>{title}</b> · {low}–{high}💰 · {energy}⚡" +
                     (f" · с {level} ур." if u["level"] < level else ""))
        rows.append((f"{emoji} {title}", f"wk:open:{key}"))
    return "\n".join(lines), kb(*[rows[i:i + 2] for i in range(0, len(rows), 2)])


async def card_view(uid: int, key: str, now: float):
    emoji, title, level, energy, _, _, about, ranks, _ = JOBS[key]
    u, st, sk = await user(uid), await state_of(uid), await skill(uid, key)
    r = rank(sk["xp"])
    low, high = pay_range(key, r)
    lines = [f"{emoji} <b>{title}</b>", f"<i>{about}</i>\n",
             f"🎖 Звание: {ranks[r]} ({r + 1}/{len(RANKS)})",
             f"📈 Опыт: {sk['xp']}" + (f"/{RANKS[r + 1][0]} до «{ranks[r + 1]}»" if r + 1 < len(RANKS) else " — максимум"),
             f"💰 За смену: {low}–{high} · ⚡ {energy} (у тебя {u['energy']})",
             f"🗓 Смен: {sk['shifts']} · заработано {sk['earned']}💰",
             "\n<b>Карьера:</b>"]
    for i, (need, mult) in enumerate(RANKS):
        lines.append(f"{'✅' if i <= r else '▫️'} {ranks[i]} — ×{mult} (опыт {need})")
    rows = []
    if st["job"] == key and st["situation"] is not None:
        case, safe, risky = JOBS[key][8][st["situation"]]
        lines.append(f"\n❗ <b>{case}</b>\nСпокойно: обычная оплата. Риск (55%): ×1.8, иначе ×0.3.")
        rows += [[(f"🐢 {safe}", "wk:safe")], [(f"🎲 {risky}", "wk:risk")]]
    elif st["job"] == key:
        left = int(st["last_shift"] + SHIFT_COOLDOWN - now)
        rows.append([(f"⏳ Отдых {left // 60 + 1} мин" if left > 0 else "▶️ Выйти на смену", f"wk:shift:{key}")])
    elif u["level"] >= level:
        rows.append([("✍️ Устроиться", f"wk:hire:{key}")])
    else:
        lines.append(f"\n🔒 Нужен {level} уровень")
    rows.append([("⬅️ Все работы", "wk:list")])
    return "\n".join(lines), kb(*rows)


async def hire(uid: int, key: str) -> str:
    u = await user(uid)
    if u["level"] < JOBS[key][2]:
        return f"Нужен {JOBS[key][2]} уровень"
    if (await state_of(uid))["situation"] is not None:
        return "Сначала закончи смену"
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("INSERT INTO work_state (user_id, job) VALUES (?,?) "
                         "ON CONFLICT(user_id) DO UPDATE SET job=excluded.job", (uid, key))
        await db.commit()
    return f"Ты теперь {JOBS[key][1]}"


async def start_shift(uid: int, key: str, now: float) -> str | None:
    """Списывает энергию и выбирает ситуацию. Возвращает текст ошибки."""
    st = await state_of(uid)
    if st["job"] != key:
        return "Ты здесь не работаешь"
    if st["situation"] is not None:
        return "Смена уже идёт"
    left = int(st["last_shift"] + SHIFT_COOLDOWN - now)
    if left > 0:
        return f"Отдохни ещё {left // 60 + 1} мин"
    energy = JOBS[key][3]
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute("UPDATE work_state SET situation=?, last_shift=? WHERE user_id=? AND job=? "
                               "AND situation IS NULL AND last_shift=?",
                               (random.randrange(len(JOBS[key][8])), now, uid, key, st["last_shift"]))
        if cur.rowcount != 1:
            return "Смена уже идёт"
        cur = await db.execute("UPDATE users SET energy=energy-? WHERE user_id=? AND energy>=?", (energy, uid, energy))
        if cur.rowcount != 1:
            return "Мало энергии!"   # без commit смена откатится
        await db.commit()
    return None


async def finish_shift(uid: int, risky: bool) -> str:
    st = await state_of(uid)
    key = st["job"]
    if key not in JOBS or st["situation"] is None:
        return "Смена уже закончена"
    ranks = JOBS[key][7]
    before = rank((await skill(uid, key))["xp"])
    pay = random.randint(*pay_range(key, before))
    xp, head = 10, "✅ Смена прошла спокойно."
    if risky:
        if random.random() < 0.55:
            pay, xp, head = int(pay * 1.8), 15, "🎉 Риск окупился!"
        else:
            pay, xp, head = int(pay * 0.3), 5, "💥 Не вышло, часть оплаты вычли."
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute("UPDATE work_state SET situation=NULL WHERE user_id=? AND situation IS NOT NULL", (uid,))
        if cur.rowcount != 1:
            return "Смена уже закончена"
        await db.execute("UPDATE users SET gold=COALESCE(gold,0)+? WHERE user_id=?", (pay, uid))
        await db.execute("INSERT INTO job_skill (user_id, job, xp, shifts, earned) VALUES (?,?,?,1,?) "
                         "ON CONFLICT(user_id, job) DO UPDATE SET xp=xp+excluded.xp, shifts=shifts+1, "
                         "earned=earned+excluded.earned", (uid, key, xp, pay))
        await db.commit()
    hero_xp = JOBS[key][3]
    await game["add_exp"](uid, hero_xp)
    note = f"{head}\n+{pay}💰, +{xp} опыта профессии, +{hero_xp} опыта героя"
    after = rank((await skill(uid, key))["xp"])
    if after > before:
        note += f"\n🎖 Повышение: {ranks[after]}!"
    return note


@router.message(F.text == WORK_BUTTON)
async def menu(message: Message):
    uid = message.from_user.id
    if not await user(uid):
        return await message.answer("Сначала /start")
    await game["regenerate"](uid)
    st = await state_of(uid)
    text, markup = await (card_view(uid, st["job"], time.time()) if st["job"] in JOBS else list_view(uid))
    await message.answer(text, reply_markup=markup, parse_mode="HTML")


@router.callback_query(F.data.startswith("wk:"))
async def work_action(callback: CallbackQuery):
    uid = callback.from_user.id
    _, act, *rest = callback.data.split(":")
    if not await user(uid) or (rest and rest[0] not in JOBS):
        return await callback.answer("Сначала /start")
    await game["regenerate"](uid)
    key = rest[0] if rest else (await state_of(uid))["job"]
    note = None
    if act == "hire":
        note = await hire(uid, key)
    elif act == "shift":
        note = await start_shift(uid, key, time.time())
    elif act in ("safe", "risk"):
        note = await finish_shift(uid, act == "risk")
    view = list_view(uid) if act == "list" or key not in JOBS else card_view(uid, key, time.time())
    text, markup = await view
    await board.card(callback, text, markup)
    await callback.answer(note, show_alert=bool(note))
