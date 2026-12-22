"""Кланы, территории и войны кланов."""
import asyncio
import random
import time
from html import escape

import aiosqlite
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from economy import DB_NAME, kb, parse_amount

CLAN_BUTTON = "🛡️ Клан"
CREATE_PRICE = 10_000
MAX_LEVEL = 10
BATTLE_SECONDS = 600      # сколько идёт сбор на бой
SAFE_SECONDS = 3600       # защита территории после захвата
JOIN_ENERGY = 10

# id: (название, доход в казну в час, сила гарнизона)
TERRITORIES = {
    1: ("Свалка", 100, 60),
    2: ("Старая заправка", 150, 100),
    3: ("Рынок выживших", 220, 150),
    4: ("Водонапорная башня", 300, 220),
    5: ("Радиовышка", 400, 300),
    6: ("Депо", 520, 400),
    7: ("Больница", 700, 550),
    8: ("Оружейный склад", 900, 750),
    9: ("Электростанция", 1200, 1000),
    10: ("Нефтебаза", 1600, 1300),
    11: ("Ракетная шахта", 2100, 1700),
    12: ("Ядро Убежища", 3000, 2500),
}

router = Router()
# Заполняется из bot.py: get_user, attack, defense, admins
game = {}
# Кланы меняют разные игроки одновременно: все изменения идут по очереди
lock = asyncio.Lock()


class Game(StatesGroup):
    clan_name = State()
    clan_donate = State()


def capacity(level: int) -> int:
    return 5 * level


def upgrade_price(level: int) -> int:
    return 25_000 * level


# ====================== БАЗА ======================

async def init_clans(db: aiosqlite.Connection):
    await db.executescript("""
        CREATE TABLE IF NOT EXISTS clans (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, name_key TEXT UNIQUE,
            leader_id INTEGER, level INTEGER DEFAULT 1, treasury INTEGER DEFAULT 0, wins INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS clan_members (user_id INTEGER PRIMARY KEY, clan_id INTEGER);
        CREATE TABLE IF NOT EXISTS clan_requests (user_id INTEGER PRIMARY KEY, clan_id INTEGER);
        CREATE TABLE IF NOT EXISTS territories (
            id INTEGER PRIMARY KEY, owner INTEGER, paid_at INTEGER DEFAULT 0, safe_until INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS battles (territory_id INTEGER PRIMARY KEY, attacker INTEGER UNIQUE, ends_at INTEGER);
        CREATE TABLE IF NOT EXISTS battle_fighters (territory_id INTEGER, user_id INTEGER, PRIMARY KEY (territory_id, user_id));
    """)
    for tid in TERRITORIES:
        await db.execute("INSERT OR IGNORE INTO territories (id) VALUES (?)", (tid,))
    await db.commit()


async def q(sql: str, *args) -> list[dict]:
    async with aiosqlite.connect(DB_NAME) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(sql, args) as cur:
            return [dict(r) for r in await cur.fetchall()]


async def one(sql: str, *args) -> dict | None:
    rows = await q(sql, *args)
    return rows[0] if rows else None


async def run(*statements: tuple):
    """Несколько изменений одной транзакцией."""
    async with aiosqlite.connect(DB_NAME) as db:
        for sql, *args in statements:
            await db.execute(sql, args)
        await db.commit()


async def clan_of(user_id: int) -> dict | None:
    return await one(
        "SELECT c.* FROM clans c JOIN clan_members m ON m.clan_id=c.id WHERE m.user_id=?", user_id
    )


async def members(clan_id: int) -> list[dict]:
    return await q(
        "SELECT u.user_id, u.name, u.level FROM clan_members m JOIN users u ON u.user_id=m.user_id "
        "WHERE m.clan_id=? ORDER BY u.level DESC", clan_id
    )


async def disband(clan_id: int):
    await run(
        ("DELETE FROM battle_fighters WHERE territory_id IN (SELECT territory_id FROM battles WHERE attacker=?)", clan_id),
        ("DELETE FROM battles WHERE attacker=?", clan_id),
        ("UPDATE territories SET owner=NULL, safe_until=0 WHERE owner=?", clan_id),
        ("DELETE FROM clan_members WHERE clan_id=?", clan_id),
        ("DELETE FROM clan_requests WHERE clan_id=?", clan_id),
        ("DELETE FROM clans WHERE id=?", clan_id),
    )


async def notify(bot: Bot, user_ids, text: str, markup=None):
    for user_id in user_ids:
        try:
            await bot.send_message(user_id, text, reply_markup=markup, parse_mode="HTML")
            await asyncio.sleep(0.05)
        except TelegramAPIError:
            pass


# ====================== ЭКРАНЫ ======================

async def clan_view(user_id: int):
    clan = await clan_of(user_id)
    if not clan:
        return (
            f"🛡️ <b>Кланы</b>\n\nТы не в клане. Создать свой стоит {CREATE_PRICE}💰.",
            kb([(f"➕ Создать клан ({CREATE_PRICE}💰)", "cl:create")],
               [("📋 Вступить в клан", "cl:list")],
               [("🗺️ Территории", "cl:map")]),
        )
    owned = [t["id"] for t in await q("SELECT id FROM territories WHERE owner=?", clan["id"])]
    income = sum(TERRITORIES[t][1] for t in owned)
    leader = clan["leader_id"] == user_id
    text = (
        f"🛡️ <b>{escape(clan['name'])}</b>\n\n"
        f"Уровень: {clan['level']}/{MAX_LEVEL}\n"
        f"👥 Участники: {len(await members(clan['id']))}/{capacity(clan['level'])}\n"
        f"💰 Казна: {clan['treasury']}\n"
        f"🗺️ Территорий: {len(owned)} (+{income}💰/час в казну)\n"
        f"🏆 Побед в боях: {clan['wins']}"
    )
    rows = [[("👥 Участники", "cl:members"), ("🗺️ Территории", "cl:map")],
            [("💰 Пожертвовать", "cl:donate"), ("🏆 Топ кланов", "cl:top")]]
    if leader:
        if clan["level"] < MAX_LEVEL:
            rows.append([(f"⬆️ +5 мест ({upgrade_price(clan['level'])}💰 из казны)", "cl:upgrade")])
        rows.append([("🎁 Раздать казну", "cl:share"), ("❌ Распустить", "cl:disband")])
    else:
        rows.append([("🚪 Выйти из клана", "cl:leave")])
    return text, kb(*rows)


async def map_view():
    rows = await q(
        "SELECT t.id, c.name, b.ends_at FROM territories t LEFT JOIN clans c ON c.id=t.owner "
        "LEFT JOIN battles b ON b.territory_id=t.id ORDER BY t.id"
    )
    lines, buttons = ["🗺️ <b>Территории</b>\n"], []
    for row in rows:
        name, income, _ = TERRITORIES[row["id"]]
        owner = f"🛡️ {escape(row['name'])}" if row["name"] else "свободна"
        fight = " ⚔️ идёт бой" if row["ends_at"] else ""
        lines.append(f"{row['id']}. {name} (+{income}/ч) — {owner}{fight}")
        buttons.append((f"{'⚔️ ' if row['ends_at'] else ''}{name}", f"cl:ter:{row['id']}"))
    return "\n".join(lines), kb(*[buttons[i:i + 2] for i in range(0, len(buttons), 2)])


async def territory_view(tid: int, user_id: int):
    name, income, garrison = TERRITORIES[tid]
    territory = await one("SELECT * FROM territories WHERE id=?", tid)
    owner = await one("SELECT * FROM clans WHERE id=?", territory["owner"]) if territory["owner"] else None
    battle = await one("SELECT * FROM battles WHERE territory_id=?", tid)
    mine = await clan_of(user_id)
    guard = f"укрепления {garrison // 2} + защитники клана" if owner else f"гарнизон {garrison}"
    text = (
        f"📍 <b>{name}</b>\nДоход: {income}💰/час\n"
        f"Владелец: {escape(owner['name']) if owner else 'никто'}\nОборона: {guard}"
    )
    rows = []
    now = time.time()
    if battle:
        attacker = await one("SELECT name FROM clans WHERE id=?", battle["attacker"])
        fighters = await q("SELECT user_id FROM battle_fighters WHERE territory_id=?", tid)
        text += (f"\n\n⚔️ Атакует {escape(attacker['name'])}. До боя {max(0, int(battle['ends_at'] - now)) // 60 + 1} мин."
                 f"\nБойцов собралось: {len(fighters)}")
        if mine and mine["id"] in (battle["attacker"], territory["owner"]):
            rows.append([(f"⚔️ Вступить в бой ({JOIN_ENERGY}⚡)", f"cl:join:{tid}")])
    elif territory["safe_until"] > now:
        text += f"\n\n🕊 Под защитой ещё {int(territory['safe_until'] - now) // 60 + 1} мин."
    elif mine and mine["id"] != territory["owner"]:
        if mine["leader_id"] == user_id:
            rows.append([(f"⚔️ Напасть ({JOIN_ENERGY}⚡)", f"cl:attack:{tid}")])
        else:
            text += "\n\nНападение объявляет лидер клана."
    rows.append([("⬅️ Карта", "cl:map")])
    return text, kb(*rows)


async def enlist(tid: int, user_id: int) -> str | None:
    """Добавляет бойца за энергию. Возвращает текст ошибки."""
    if await one("SELECT 1 FROM battle_fighters WHERE territory_id=? AND user_id=?", tid, user_id):
        return "Ты уже в этом бою"
    user = await game["get_user"](user_id)
    if (user.get("energy") or 0) < JOIN_ENERGY:
        return "Мало энергии!"
    await run(
        ("UPDATE users SET energy=energy-? WHERE user_id=?", JOIN_ENERGY, user_id),
        ("INSERT INTO battle_fighters (territory_id, user_id) VALUES (?, ?)", tid, user_id),
    )


# ====================== МЕНЮ ======================

@router.message(F.text == CLAN_BUTTON)
async def clan_menu(message: Message):
    if not await game["get_user"](message.from_user.id):
        return await message.answer("Сначала /start")
    text, markup = await clan_view(message.from_user.id)
    await message.answer(text, reply_markup=markup, parse_mode="HTML")


@router.message(Game.clan_name)
async def clan_create(message: Message, state: FSMContext):
    uid = message.from_user.id
    name = " ".join((message.text or "").split())
    if not 3 <= len(name) <= 20:
        return await message.answer("Название — от 3 до 20 символов. Напиши другое.")
    async with lock:
        if await clan_of(uid):
            await state.set_state(None)
            return await message.answer("Ты уже в клане.")
        if await one("SELECT 1 FROM clans WHERE name_key=?", name.casefold()):
            return await message.answer("Такое название занято. Напиши другое.")
        await state.set_state(None)
        async with aiosqlite.connect(DB_NAME) as db:
            cur = await db.execute(
                "UPDATE users SET gold=gold-? WHERE user_id=? AND gold>=?", (CREATE_PRICE, uid, CREATE_PRICE)
            )
            if cur.rowcount != 1:
                return await message.answer(f"Нужно {CREATE_PRICE}💰 на руках.")
            cur = await db.execute(
                "INSERT INTO clans (name, name_key, leader_id) VALUES (?, ?, ?)", (name, name.casefold(), uid)
            )
            await db.execute("INSERT INTO clan_members (user_id, clan_id) VALUES (?, ?)", (uid, cur.lastrowid))
            await db.execute("DELETE FROM clan_requests WHERE user_id=?", (uid,))
            await db.commit()
    await message.answer(f"✅ Клан <b>{escape(name)}</b> создан! Открой «{CLAN_BUTTON}».", parse_mode="HTML")


@router.message(Game.clan_donate)
async def clan_donate(message: Message, state: FSMContext):
    uid = message.from_user.id
    amount = parse_amount(message.text)
    if not amount:
        return await message.answer("Нужно число больше нуля.")
    await state.set_state(None)
    async with lock:
        clan = await clan_of(uid)
        if not clan:
            return await message.answer("Ты не в клане.")
        async with aiosqlite.connect(DB_NAME) as db:
            cur = await db.execute("UPDATE users SET gold=gold-? WHERE user_id=? AND gold>=?", (amount, uid, amount))
            if cur.rowcount != 1:
                return await message.answer("Мало золота.")
            await db.execute("UPDATE clans SET treasury=treasury+? WHERE id=?", (amount, clan["id"]))
            await db.commit()
    await message.answer(f"✅ В казну клана внесено {amount}💰")


@router.callback_query(F.data.startswith("cl:"))
async def clan_action(callback: CallbackQuery, state: FSMContext, bot: Bot):
    _, action, *args = callback.data.split(":")
    uid = callback.from_user.id
    if not await game["get_user"](uid):
        return await callback.answer("Сначала /start", show_alert=True)
    outbox = []  # уведомления отправляются после снятия блокировки

    async def show(view):
        try:
            await callback.message.edit_text(view[0], reply_markup=view[1], parse_mode="HTML")
        except TelegramAPIError:
            pass

    async def alert(text):
        await callback.answer(text, show_alert=True)

    async with lock:
        clan = await clan_of(uid)
        leader = bool(clan) and clan["leader_id"] == uid

        if action == "home":
            await show(await clan_view(uid))
        elif action == "create":
            if clan:
                return await alert("Ты уже в клане")
            await state.set_state(Game.clan_name)
            await callback.message.answer("Напиши название клана (3–20 символов):")
        elif action == "donate" and clan:
            await state.set_state(Game.clan_donate)
            await callback.message.answer("Сколько золота внести в казну?")
        elif action == "list":
            rows = []
            for c in await q(
                "SELECT c.id, c.name, c.level, COUNT(m.user_id) AS n FROM clans c "
                "LEFT JOIN clan_members m ON m.clan_id=c.id GROUP BY c.id ORDER BY c.wins DESC, c.level DESC"
            ):
                if c["n"] < capacity(c["level"]) and len(rows) < 30:
                    rows.append([(f"{c['name']} ({c['n']}/{capacity(c['level'])})", f"cl:apply:{c['id']}")])
            rows.append([("⬅️ Назад", "cl:home")])
            await show(("📋 Выбери клан, чтобы подать заявку:", kb(*rows)))
        elif action == "apply":
            target = await one("SELECT * FROM clans WHERE id=?", int(args[0]))
            if clan or not target:
                return await alert("Нельзя подать заявку")
            await run(("INSERT OR REPLACE INTO clan_requests (user_id, clan_id) VALUES (?, ?)", uid, target["id"]))
            user = await game["get_user"](uid)
            outbox.append(([target["leader_id"]], f"📨 {escape(user['name'])} ({user['level']} ур.) просится в клан",
                           kb([("✅ Принять", f"cl:acc:{uid}"), ("❌ Отклонить", f"cl:rej:{uid}")])))
            await alert("Заявка отправлена лидеру")
        elif action in ("acc", "rej"):
            who = int(args[0])
            request = await one("SELECT * FROM clan_requests WHERE user_id=?", who)
            if not leader or not request or request["clan_id"] != clan["id"]:
                return await alert("Заявка уже неактуальна")
            if action == "acc":
                if len(await members(clan["id"])) >= capacity(clan["level"]):
                    return await alert("Нет мест: улучши клан")
                if await clan_of(who):
                    return await alert("Игрок уже в клане")
                await run(("INSERT INTO clan_members (user_id, clan_id) VALUES (?, ?)", who, clan["id"]),
                          ("DELETE FROM clan_requests WHERE user_id=?", who))
                outbox.append(([who], f"✅ Тебя приняли в клан <b>{escape(clan['name'])}</b>", None))
                await show(("✅ Принят в клан", None))
            else:
                await run(("DELETE FROM clan_requests WHERE user_id=?", who))
                outbox.append(([who], f"❌ Клан {escape(clan['name'])} отклонил заявку", None))
                await show(("Заявка отклонена", None))
        elif action == "members" and clan:
            lines, rows = [f"👥 <b>{escape(clan['name'])}</b>\n"], []
            for m in await members(clan["id"]):
                crown = "👑 " if m["user_id"] == clan["leader_id"] else ""
                lines.append(f"{crown}{escape(m['name'])} — {m['level']} ур. (<code>{m['user_id']}</code>)")
                if leader and m["user_id"] != uid:
                    rows.append([(f"👑 Лидер: {m['name'][:15]}", f"cl:boss:{m['user_id']}"),
                                 (f"🚫 Выгнать", f"cl:kick:{m['user_id']}")])
            rows.append([("⬅️ Назад", "cl:home")])
            await show(("\n".join(lines), kb(*rows)))
        elif action in ("kick", "boss"):
            who = int(args[0])
            other = await clan_of(who)
            if not leader or who == uid or not other or other["id"] != clan["id"]:
                return await alert("Нельзя")
            if action == "kick":
                await run(("DELETE FROM clan_members WHERE user_id=?", who))
                outbox.append(([who], f"🚫 Тебя выгнали из клана {escape(clan['name'])}", None))
            else:
                await run(("UPDATE clans SET leader_id=? WHERE id=?", who, clan["id"]))
                outbox.append(([who], f"👑 Ты теперь лидер клана {escape(clan['name'])}", None))
            await show(await clan_view(uid))
        elif action == "leave" and clan:
            if leader:
                return await alert("Сначала передай лидерство или распусти клан")
            await run(("DELETE FROM clan_members WHERE user_id=?", uid))
            await show(await clan_view(uid))
        elif action == "upgrade" and leader:
            price = upgrade_price(clan["level"])
            if clan["level"] >= MAX_LEVEL:
                return await alert("Максимальный уровень")
            if clan["treasury"] < price:
                return await alert(f"В казне нужно {price}💰")
            await run(("UPDATE clans SET treasury=treasury-?, level=level+1 WHERE id=?", price, clan["id"]))
            await show(await clan_view(uid))
        elif action == "share" and leader:
            ids = [m["user_id"] for m in await members(clan["id"])]
            part = clan["treasury"] // len(ids)
            if not part:
                return await alert("Казна пуста")
            await run(("UPDATE clans SET treasury=treasury-? WHERE id=?", part * len(ids), clan["id"]),
                      *[("UPDATE users SET gold=COALESCE(gold,0)+? WHERE user_id=?", part, i) for i in ids])
            outbox.append((ids, f"🎁 Казна клана разделена: +{part}💰", None))
            await show(await clan_view(uid))
        elif action == "disband" and leader:
            await show(("Точно распустить клан? Казна и территории пропадут.",
                        kb([("❌ Да, распустить", f"cl:disbandyes:{clan['id']}")], [("⬅️ Отмена", "cl:home")])))
        elif action == "disbandyes" and leader and clan["id"] == int(args[0]):
            ids = [m["user_id"] for m in await members(clan["id"]) if m["user_id"] != uid]
            await disband(clan["id"])
            outbox.append((ids, f"Клан {escape(clan['name'])} распущен", None))
            await show(("Клан распущен.", None))
        elif action == "top":
            lines = ["🏆 <b>Топ кланов</b>\n"]
            for i, c in enumerate(await q(
                "SELECT c.name, c.level, c.wins, COUNT(t.id) AS lands FROM clans c "
                "LEFT JOIN territories t ON t.owner=c.id GROUP BY c.id ORDER BY lands DESC, c.wins DESC LIMIT 10"
            ), 1):
                lines.append(f"{i}. {escape(c['name'])} — 🗺️{c['lands']} 🏆{c['wins']} ур.{c['level']}")
            await show(("\n".join(lines), kb([("⬅️ Назад", "cl:home")])))
        elif action == "map":
            await show(await map_view())
        elif action == "ter" and int(args[0]) in TERRITORIES:
            await show(await territory_view(int(args[0]), uid))
        elif action == "attack" and leader and int(args[0]) in TERRITORIES:
            tid = int(args[0])
            territory = await one("SELECT * FROM territories WHERE id=?", tid)
            if territory["owner"] == clan["id"]:
                return await alert("Это уже ваша территория")
            if territory["safe_until"] > time.time():
                return await alert("Территория под защитой")
            if await one("SELECT 1 FROM battles WHERE territory_id=? OR attacker=?", tid, clan["id"]):
                return await alert("Здесь уже идёт бой или ваш клан уже нападает")
            if (error := await enlist(tid, uid)):
                return await alert(error)
            await run(("INSERT INTO battles (territory_id, attacker, ends_at) VALUES (?, ?, ?)",
                       tid, clan["id"], int(time.time()) + BATTLE_SECONDS))
            sides = [m["user_id"] for m in await members(clan["id"])]
            if territory["owner"]:
                sides += [m["user_id"] for m in await members(territory["owner"])]
            outbox.append((
                [s for s in sides if s != uid],
                f"⚔️ <b>Война кланов!</b>\n{escape(clan['name'])} нападает на «{TERRITORIES[tid][0]}». "
                f"Бой через {BATTLE_SECONDS // 60} минут.",
                kb([(f"⚔️ Вступить в бой ({JOIN_ENERGY}⚡)", f"cl:join:{tid}")]),
            ))
            await show(await territory_view(tid, uid))
        elif action == "join" and int(args[0]) in TERRITORIES:
            tid = int(args[0])
            battle = await one("SELECT * FROM battles WHERE territory_id=?", tid)
            territory = await one("SELECT * FROM territories WHERE id=?", tid)
            if not battle or battle["ends_at"] <= time.time():
                return await alert("Бой уже закончен")
            if not clan or clan["id"] not in (battle["attacker"], territory["owner"]):
                return await alert("Твой клан не участвует в этом бою")
            if (error := await enlist(tid, uid)):
                return await alert(error)
            await show(await territory_view(tid, uid))
        else:
            return await alert("Действие недоступно")

    try:
        await callback.answer()
    except TelegramAPIError:
        pass
    for message in outbox:
        await notify(bot, *message)


# ====================== БОИ И ДОХОД ======================

async def side_power(tid: int, clan_id: int) -> int:
    total = 0
    for row in await q(
        "SELECT f.user_id FROM battle_fighters f JOIN clan_members m ON m.user_id=f.user_id "
        "WHERE f.territory_id=? AND m.clan_id=?", tid, clan_id
    ):
        user = await game["get_user"](row["user_id"])
        total += game["attack"](user) + game["defense"](user)
    return total


async def resolve_battle(battle: dict):
    """Считает исход боя. Возвращает уведомление (кому, текст)."""
    tid, attacker_id = battle["territory_id"], battle["attacker"]
    name, _, garrison = TERRITORIES[tid]
    territory = await one("SELECT * FROM territories WHERE id=?", tid)
    owner_id = territory["owner"]
    attack = int(await side_power(tid, attacker_id) * random.uniform(0.85, 1.15))
    defense = garrison if not owner_id else garrison // 2 + await side_power(tid, owner_id)
    defense = int(defense * random.uniform(0.85, 1.15))
    won = attack > defense

    attacker = await one("SELECT * FROM clans WHERE id=?", attacker_id)
    ids = [m["user_id"] for m in await members(attacker_id)]
    if owner_id:
        ids += [m["user_id"] for m in await members(owner_id)]

    statements = [("DELETE FROM battles WHERE territory_id=?", tid),
                  ("DELETE FROM battle_fighters WHERE territory_id=?", tid)]
    if won:
        now = int(time.time())
        statements += [
            ("UPDATE territories SET owner=?, paid_at=?, safe_until=? WHERE id=?",
             attacker_id, now, now + SAFE_SECONDS, tid),
            ("UPDATE clans SET wins=wins+1 WHERE id=?", attacker_id),
        ]
    elif owner_id:
        statements.append(("UPDATE clans SET wins=wins+1 WHERE id=?", owner_id))
    await run(*statements)

    result = "захватил территорию" if won else "отбит"
    return ids, (f"⚔️ <b>Бой за «{name}» окончен</b>\n{escape(attacker['name'])} {result}!\n"
                 f"Атака {attack} против обороны {defense}")


async def clan_tick(bot: Bot):
    """Раз в минуту: доход с территорий и бои, у которых кончился сбор."""
    outbox = []
    async with lock:
        now = int(time.time())
        for t in await q("SELECT * FROM territories WHERE owner IS NOT NULL"):
            hours = (now - t["paid_at"]) // 3600
            if hours > 0:
                await run(
                    ("UPDATE clans SET treasury=treasury+? WHERE id=?", hours * TERRITORIES[t["id"]][1], t["owner"]),
                    ("UPDATE territories SET paid_at=paid_at+? WHERE id=?", hours * 3600, t["id"]),
                )
        for battle in await q("SELECT * FROM battles WHERE ends_at<=?", now):
            outbox.append(await resolve_battle(battle))
    for ids, text in outbox:
        await notify(bot, ids, text)


# ====================== АДМИН ======================

def is_admin(message: Message) -> bool:
    return message.from_user.id in game["admins"]


@router.message(Command("clans"), is_admin)
async def admin_clans(message: Message):
    rows = await q("SELECT c.*, COUNT(m.user_id) AS n FROM clans c LEFT JOIN clan_members m "
                   "ON m.clan_id=c.id GROUP BY c.id ORDER BY c.id LIMIT 40")
    lines = [f"#{c['id']} {escape(c['name'])} — {c['n']}/{capacity(c['level'])}, казна {c['treasury']}, "
             f"лидер <code>{c['leader_id']}</code>" for c in rows]
    await message.answer("\n".join(lines) or "Кланов пока нет.", parse_mode="HTML")


@router.message(Command("clangold"), is_admin)
async def admin_clan_gold(message: Message):
    parts = message.text.split()
    amount = parse_amount(parts[2]) if len(parts) == 3 else None
    clan_id = parse_amount(parts[1]) if len(parts) == 3 else None
    if not amount or not clan_id or not await one("SELECT 1 FROM clans WHERE id=?", clan_id):
        return await message.answer("Использование: /clangold номер_клана сумма (номера — в /clans)")
    async with lock:
        await run(("UPDATE clans SET treasury=treasury+? WHERE id=?", amount, clan_id))
    await message.answer(f"✅ В казну клана #{clan_id} добавлено {amount}")


@router.message(Command("delclan"), is_admin)
async def admin_del_clan(message: Message):
    parts = message.text.split()
    clan_id = parse_amount(parts[1]) if len(parts) == 2 else None
    if not clan_id or not await one("SELECT 1 FROM clans WHERE id=?", clan_id):
        return await message.answer("Использование: /delclan номер_клана (номера — в /clans)")
    async with lock:
        await disband(clan_id)
    await message.answer(f"✅ Клан #{clan_id} удалён")


@router.message(Command("freeland"), is_admin)
async def admin_free_land(message: Message):
    parts = message.text.split()
    tid = parse_amount(parts[1]) if len(parts) == 2 else None
    if tid not in TERRITORIES:
        return await message.answer("Использование: /freeland номер_территории (1–12)")
    async with lock:
        await run(("DELETE FROM battles WHERE territory_id=?", tid),
                  ("DELETE FROM battle_fighters WHERE territory_id=?", tid),
                  ("UPDATE territories SET owner=NULL, safe_until=0 WHERE id=?", tid))
    await message.answer(f"✅ Территория «{TERRITORIES[tid][0]}» освобождена")
