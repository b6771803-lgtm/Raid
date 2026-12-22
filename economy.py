"""Банк и казино (рулетка, мины).

Все списания и начисления — одним SQL-запросом или транзакцией, чтобы деньги
нельзя было потратить дважды.
"""
import os
import random
from math import comb

import aiosqlite
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

DB_NAME = os.getenv("DB_PATH", "raiders.db")

BANK_BUTTON = "🏦 Банк"
CASINO_BUTTON = "🎰 Казино"

MIN_BET = 10
MAX_BET = 100_000
MINES_CELLS = 25
MINES_MAX_MULT = 100.0
INTEREST_PERCENT = 5              # в сутки
INTEREST_CAP = 1_000_000          # проценты начисляются не больше чем на эту сумму
DAY = 86_400

router = Router()


class Money(StatesGroup):
    deposit = State()
    withdraw = State()
    transfer_id = State()
    transfer_amount = State()
    roulette_bet = State()
    mines_bet = State()


# ====================== ДЕНЬГИ ======================

async def init_economy(db: aiosqlite.Connection):
    await db.execute("""
        CREATE TABLE IF NOT EXISTS mines_games (
            user_id INTEGER PRIMARY KEY,
            game_id INTEGER,
            bet INTEGER,
            mines TEXT,
            opened TEXT
        )
    """)
    await db.commit()


async def init_interest(db: aiosqlite.Connection):
    # bank_base — наименьший остаток за текущие сутки: проценты идут только на него,
    # поэтому внести деньги за минуту до начисления и забрать их не выйдет
    await db.execute("""
        CREATE TRIGGER IF NOT EXISTS bank_base_track AFTER UPDATE OF bank ON users
        BEGIN
            UPDATE users SET
                bank_base = CASE WHEN COALESCE(OLD.bank, 0) = 0 AND NEW.bank > 0 THEN NEW.bank
                                 ELSE MIN(COALESCE(bank_base, 0), NEW.bank) END,
                bank_at = CASE WHEN COALESCE(OLD.bank, 0) = 0 AND NEW.bank > 0
                               THEN CAST(strftime('%s', 'now') AS INTEGER) ELSE bank_at END
            WHERE user_id = NEW.user_id;
        END
    """)
    await db.commit()


async def accrue_interest(now: int):
    """Начисляет проценты тем, у кого прошли сутки."""
    due = now - DAY
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            "UPDATE users SET bank = bank + MIN(COALESCE(bank_base, 0), ?) * ? / 100 "
            "WHERE bank > 0 AND bank_at <= ?",
            (INTEREST_CAP, INTEREST_PERCENT, due),
        )
        await db.execute(
            "UPDATE users SET bank_base = bank, bank_at = ? WHERE bank > 0 AND (bank_at IS NULL OR bank_at <= ?)",
            (now, due),
        )
        await db.commit()


async def balances(user_id: int):
    """(на руках, в банке) или None, если игрока нет."""
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT gold, bank FROM users WHERE user_id=?", (user_id,)) as cur:
            row = await cur.fetchone()
    return (row[0] or 0, row[1] or 0) if row else None


async def move(user_id: int, amount: int, to_bank: bool) -> bool:
    src, dst = ("gold", "bank") if to_bank else ("bank", "gold")
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute(
            f"UPDATE users SET {src}={src}-?, {dst}=COALESCE({dst},0)+? WHERE user_id=? AND {src}>=?",
            (amount, amount, user_id, amount),
        )
        await db.commit()
        return cur.rowcount == 1


async def transfer(sender: int, receiver: int, amount: int) -> bool:
    """Перевод со счёта на счёт."""
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute(
            "UPDATE users SET bank=bank-? WHERE user_id=? AND bank>=?", (amount, sender, amount)
        )
        if cur.rowcount != 1:
            return False
        cur = await db.execute(
            "UPDATE users SET bank=COALESCE(bank,0)+? WHERE user_id=?", (amount, receiver)
        )
        if cur.rowcount != 1:
            await db.rollback()
            return False
        await db.commit()
        return True


async def take_gold(user_id: int, amount: int) -> bool:
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute(
            "UPDATE users SET gold=gold-? WHERE user_id=? AND gold>=?", (amount, user_id, amount)
        )
        await db.commit()
        return cur.rowcount == 1


async def give_gold(user_id: int, amount: int):
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("UPDATE users SET gold=COALESCE(gold,0)+? WHERE user_id=?", (amount, user_id))
        await db.commit()


def parse_amount(text: str):
    text = (text or "").replace(" ", "")
    if not (text.isascii() and text.isdigit()) or len(text) > 12:
        return None
    return int(text) or None


def kb(*rows):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t, callback_data=d) for t, d in row] for row in rows
    ])


# ====================== БАНК ======================

async def bank_view(user_id: int):
    money = await balances(user_id)
    if not money:
        return "Сначала /start", None
    gold, bank = money
    text = (
        f"🏦 <b>Банк Убежища</b>\n\n"
        f"💰 На руках: {gold}\n"
        f"🏦 На счёте: {bank}\n\n"
        f"📈 Вклад растёт на {INTEREST_PERCENT}% каждые сутки (на сумму до {INTEREST_CAP}).\n"
        f"Деньги на счёте не теряются в PvP.\n"
        f"Переводы идут со счёта на счёт.\n"
        f"Твой ID: <code>{user_id}</code>"
    )
    return text, kb(
        [("📥 Внести", "bank_deposit"), ("📤 Снять", "bank_withdraw")],
        [("💸 Перевести", "bank_transfer")],
    )


@router.message(F.text == BANK_BUTTON)
async def bank_menu(message: Message, state: FSMContext):
    text, markup = await bank_view(message.from_user.id)
    await message.answer(text, reply_markup=markup, parse_mode="HTML")


@router.callback_query(F.data.in_({"bank_deposit", "bank_withdraw", "bank_transfer"}))
async def bank_action(callback: CallbackQuery, state: FSMContext):
    if not await balances(callback.from_user.id):
        return await callback.answer("Сначала /start", show_alert=True)
    new_state, prompt = {
        "bank_deposit": (Money.deposit, "Сколько внести? Напиши число или «все»."),
        "bank_withdraw": (Money.withdraw, "Сколько снять? Напиши число или «все»."),
        "bank_transfer": (Money.transfer_id, "Введи ID получателя (он виден в профиле и в банке):"),
    }[callback.data]
    await state.set_state(new_state)
    await callback.message.answer(prompt)
    await callback.answer()


async def process_move(message: Message, state: FSMContext, to_bank: bool):
    uid = message.from_user.id
    money = await balances(uid)
    if (message.text or "").strip().lower() in ("все", "всё"):
        amount = money[0 if to_bank else 1] or None
    else:
        amount = parse_amount(message.text)
    if not amount:
        return await message.answer("Нужно число больше нуля.")
    await state.clear()
    if not await move(uid, amount, to_bank):
        return await message.answer("Недостаточно денег.")
    gold, bank = await balances(uid)
    verb = "Внесено" if to_bank else "Снято"
    await message.answer(f"✅ {verb} {amount}💰\nНа руках: {gold} | На счёте: {bank}")


@router.message(Money.deposit)
async def process_deposit(message: Message, state: FSMContext):
    await process_move(message, state, to_bank=True)


@router.message(Money.withdraw)
async def process_withdraw(message: Message, state: FSMContext):
    await process_move(message, state, to_bank=False)


@router.message(Money.transfer_id)
async def process_transfer_id(message: Message, state: FSMContext):
    target = parse_amount(message.text)
    if not target:
        return await message.answer("Нужен числовой ID.")
    if target == message.from_user.id:
        return await message.answer("Нельзя перевести самому себе. Введи другой ID.")
    if not await balances(target):
        return await message.answer("Игрок не найден. Введи другой ID.")
    await state.update_data(transfer_to=target)
    await state.set_state(Money.transfer_amount)
    _, bank = await balances(message.from_user.id)
    await message.answer(f"Сколько перевести? На счёте {bank}💰")


@router.message(Money.transfer_amount)
async def process_transfer_amount(message: Message, state: FSMContext, bot: Bot):
    amount = parse_amount(message.text)
    if not amount:
        return await message.answer("Нужно число больше нуля.")
    target = (await state.get_data()).get("transfer_to")
    await state.clear()
    if not await transfer(message.from_user.id, target, amount):
        return await message.answer("Недостаточно денег на счёте.")
    await message.answer(f"✅ Переведено {amount}💰 игроку {target}")
    try:
        await bot.send_message(target, f"💸 {message.from_user.full_name} перевёл тебе {amount}💰 на счёт в банке")
    except TelegramAPIError:
        pass


# ====================== КАЗИНО ======================

@router.message(F.text == CASINO_BUTTON)
async def casino_menu(message: Message):
    money = await balances(message.from_user.id)
    if not money:
        return await message.answer("Сначала /start")
    await message.answer(
        f"🎰 <b>Казино</b>\n\n💰 На руках: {money[0]}\nСтавка: от {MIN_BET} до {MAX_BET}",
        reply_markup=kb([("🎡 Рулетка", "cas_roulette"), ("💣 Мины", "cas_mines")],
                        [("🃏 Блэкджек", "cas_bj"), ("🪙 Орёл и решка", "cas_coin")],
                        [("🂡 Дурак на 2–6 игроков", "cas_durak")]),
        parse_mode="HTML",
    )


async def take_bet(message: Message) -> int | None:
    """Проверяет ставку из сообщения и списывает её."""
    bet = parse_amount(message.text)
    if not bet or not MIN_BET <= bet <= MAX_BET:
        await message.answer(f"Ставка — число от {MIN_BET} до {MAX_BET}.")
        return None
    if not await take_gold(message.from_user.id, bet):
        await message.answer("Мало золота. Напиши ставку меньше.")
        return None
    return bet


# ---------- Рулетка ----------

RED = {1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36}
ROULETTE = {
    "red": ("🔴 Красное", 2, lambda n: n in RED),
    "black": ("⚫ Чёрное", 2, lambda n: n != 0 and n not in RED),
    "even": ("Чёт", 2, lambda n: n != 0 and n % 2 == 0),
    "odd": ("Нечет", 2, lambda n: n % 2 == 1),
    "zero": ("🟢 Зеро", 36, lambda n: n == 0),
}


def roulette_kb():
    def button(key):
        name, mult, _ = ROULETTE[key]
        return f"{name} ×{mult}", f"rl_{key}"
    return kb([button("red"), button("black")], [button("even"), button("odd")], [button("zero")])


@router.callback_query(F.data == "cas_roulette")
async def roulette_start(callback: CallbackQuery, state: FSMContext):
    await state.set_state(Money.roulette_bet)
    await callback.message.answer(f"🎡 Напиши ставку ({MIN_BET}–{MAX_BET}):")
    await callback.answer()


@router.message(Money.roulette_bet)
async def roulette_bet(message: Message, state: FSMContext):
    bet = parse_amount(message.text)
    if not bet or not MIN_BET <= bet <= MAX_BET:
        return await message.answer(f"Ставка — число от {MIN_BET} до {MAX_BET}.")
    # Деньги списываются только при выборе, на что ставить
    await state.set_state(None)
    await state.update_data(roulette=bet)
    await message.answer(f"Ставка {bet}💰. На что ставим?", reply_markup=roulette_kb())


@router.callback_query(F.data.startswith("rl_"))
async def roulette_spin(callback: CallbackQuery, state: FSMContext):
    choice = ROULETTE.get(callback.data[3:])
    bet = (await state.get_data()).get("roulette")
    if not choice or not bet:
        return await callback.answer("Ставка устарела, сделай новую", show_alert=True)
    if not await take_gold(callback.from_user.id, bet):
        return await callback.answer("Мало золота!", show_alert=True)
    name, mult, wins = choice
    number = random.randrange(37)
    color = "🟢" if number == 0 else "🔴" if number in RED else "⚫"
    if wins(number):
        await give_gold(callback.from_user.id, bet * mult)
        result = f"🎉 Выигрыш <b>{bet * mult}💰</b>"
    else:
        result = f"💸 Проигрыш {bet}💰"
    gold, _ = await balances(callback.from_user.id)
    await callback.message.edit_text(
        f"🎡 Выпало {color} <b>{number}</b>\nТы ставил: {name}\n\n{result}\nНа руках: {gold}💰\n\n"
        f"Ещё раз с той же ставкой {bet}💰:",
        reply_markup=roulette_kb(),
        parse_mode="HTML",
    )
    await callback.answer()


# ---------- Мины ----------

def mines_multiplier(mines: int, opened: int) -> float:
    """Честный множитель по вероятности минус 3% казино, не выше MINES_MAX_MULT."""
    if opened == 0:
        return 1.0
    fair = comb(MINES_CELLS, opened) / comb(MINES_CELLS - mines, opened)
    return min(round(fair * 0.97, 2), MINES_MAX_MULT)


async def load_game(user_id: int):
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            "SELECT game_id, bet, mines, opened FROM mines_games WHERE user_id=?", (user_id,)
        ) as cur:
            row = await cur.fetchone()
    if not row:
        return None
    cells = lambda s: {int(x) for x in s.split(",") if x}
    return {"id": row[0], "bet": row[1], "mines": cells(row[2]), "opened": cells(row[3])}


async def finish_game(user_id: int, payout: int = 0):
    """Удаляет игру и в той же транзакции платит выигрыш."""
    async with aiosqlite.connect(DB_NAME) as db:
        cur = await db.execute("DELETE FROM mines_games WHERE user_id=?", (user_id,))
        if cur.rowcount == 1 and payout:
            await db.execute("UPDATE users SET gold=COALESCE(gold,0)+? WHERE user_id=?", (payout, user_id))
        await db.commit()


def mines_board(game: dict, reveal: bool = False) -> InlineKeyboardMarkup:
    def cell(i):
        if reveal and i in game["mines"]:
            text = "💣"
        elif i in game["opened"]:
            text = "💎"
        else:
            text = "▫️"
        return text, "mn_done" if reveal else f"mn_{game['id']}_{i}"

    rows = [[cell(r * 5 + c) for c in range(5)] for r in range(5)]
    if not reveal and game["opened"]:
        win = int(game["bet"] * mines_multiplier(len(game["mines"]), len(game["opened"])))
        rows.append([(f"💰 Забрать {win}", f"mn_{game['id']}_cash")])
    return kb(*rows)


def mines_text(game: dict) -> str:
    count, opened = len(game["mines"]), len(game["opened"])
    return (
        f"💣 <b>Мины</b> — {count} мин на 25 клеток\n"
        f"Ставка: {game['bet']}💰\n"
        f"Множитель: ×{mines_multiplier(count, opened)} "
        f"(следующий ×{mines_multiplier(count, opened + 1)})"
    )


@router.callback_query(F.data == "cas_mines")
async def mines_start(callback: CallbackQuery, state: FSMContext):
    if not await balances(callback.from_user.id):
        return await callback.answer("Сначала /start", show_alert=True)
    game = await load_game(callback.from_user.id)
    if game:
        await callback.message.answer(mines_text(game), reply_markup=mines_board(game), parse_mode="HTML")
    else:
        await callback.message.answer(
            "Сколько мин на поле?",
            reply_markup=kb([("3 💣", "mines_3"), ("5 💣", "mines_5"), ("10 💣", "mines_10")]),
        )
    await callback.answer()


@router.callback_query(F.data.in_({"mines_3", "mines_5", "mines_10"}))
async def mines_count(callback: CallbackQuery, state: FSMContext):
    await state.set_state(Money.mines_bet)
    await state.update_data(mines_count=int(callback.data.split("_")[1]))
    await callback.message.answer(f"💣 Напиши ставку ({MIN_BET}–{MAX_BET}):")
    await callback.answer()


@router.message(Money.mines_bet)
async def mines_bet(message: Message, state: FSMContext):
    uid = message.from_user.id
    count = (await state.get_data()).get("mines_count", 3)
    if await load_game(uid):
        await state.set_state(None)
        return await message.answer("Сначала доиграй прошлую партию: Казино → Мины.")
    bet = await take_bet(message)
    if not bet:
        return
    await state.set_state(None)
    game = {"id": random.randrange(1, 10**9), "bet": bet,
            "mines": set(random.sample(range(MINES_CELLS), count)), "opened": set()}
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            "INSERT INTO mines_games (user_id, game_id, bet, mines, opened) VALUES (?, ?, ?, ?, '')",
            (uid, game["id"], bet, ",".join(map(str, game["mines"]))),
        )
        await db.commit()
    await message.answer(mines_text(game), reply_markup=mines_board(game), parse_mode="HTML")


@router.callback_query(F.data.startswith("mn_"))
async def mines_move(callback: CallbackQuery):
    uid = callback.from_user.id
    parts = callback.data.split("_")
    game = await load_game(uid)
    if len(parts) != 3 or not game or str(game["id"]) != parts[1]:
        return await callback.answer("Эта партия уже закончена")

    if parts[2] != "cash":
        cell = int(parts[2])
        if cell in game["opened"]:
            return await callback.answer()
        if cell in game["mines"]:
            await finish_game(uid)
            await callback.message.edit_text(
                f"💥 <b>Мина!</b> Ставка {game['bet']}💰 сгорела.",
                reply_markup=mines_board(game, reveal=True), parse_mode="HTML",
            )
            return await callback.answer()
        game["opened"].add(cell)

    count, opened = len(game["mines"]), len(game["opened"])
    mult = mines_multiplier(count, opened)
    finished = parts[2] == "cash" or opened == MINES_CELLS - count or mult >= MINES_MAX_MULT
    if finished:
        win = int(game["bet"] * mult)
        await finish_game(uid, win)
        await callback.message.edit_text(
            f"🎉 Забрал <b>{win}💰</b> (×{mult})",
            reply_markup=mines_board(game, reveal=True), parse_mode="HTML",
        )
    else:
        async with aiosqlite.connect(DB_NAME) as db:
            await db.execute(
                "UPDATE mines_games SET opened=? WHERE user_id=?",
                (",".join(map(str, game["opened"])), uid),
            )
            await db.commit()
        await callback.message.edit_text(mines_text(game), reply_markup=mines_board(game), parse_mode="HTML")
    await callback.answer()
