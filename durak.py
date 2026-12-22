"""Подкидной дурак на двоих, колода 36 карт."""
import random
import time
from html import escape

import aiosqlite
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

import board
import matches
from economy import DB_NAME, MAX_BET, MIN_BET, balances, kb, parse_amount

IDLE_LIMIT = 300
RANKS = ["6", "7", "8", "9", "10", "J", "Q", "K", "A"]
SUITS = ["♠", "♥", "♦", "♣"]

router = Router()


class Game(StatesGroup):
    durak_stake = State()
    durak_id = State()


# ====================== ПРАВИЛА ======================
# Карта — число 0..35: масть = c // 9, достоинство = c % 9

def name(card: int) -> str:
    return RANKS[card % 9] + SUITS[card // 9]


def beats(defence: int, attack: int, trump: int) -> bool:
    if defence // 9 == attack // 9:
        return defence % 9 > attack % 9
    return defence // 9 == trump


def deal(p1: int, p2: int, deck: list[int] | None = None) -> dict:
    if deck is None:
        deck = random.sample(range(36), 36)
    trump = deck[-1] // 9
    hands = {str(p1): deck[:6], str(p2): deck[6:12]}
    # Первым ходит тот, у кого младший козырь
    trumps = [(card, int(uid)) for uid, hand in hands.items() for card in hand if card // 9 == trump]
    attacker = min(trumps)[1] if trumps else p1
    return {"status": "active", "players": [p1, p2], "deck": deck[12:], "trump_card": deck[-1],
            "hands": hands, "attacker": attacker, "table": [], "taking": False, "winner": None, "note": ""}


def defender(state: dict) -> int:
    p1, p2 = state["players"]
    return p2 if state["attacker"] == p1 else p1


def unbeaten(state: dict) -> list[int]:
    return [i for i, (_, d) in enumerate(state["table"]) if d is None]


def can_attack(state: dict, card: int) -> bool:
    table = state["table"]
    if len(table) >= 6 or len(unbeaten(state)) >= len(state["hands"][str(defender(state))]):
        return False
    return not table or card % 9 in {c % 9 for pair in table for c in pair if c is not None}


def end_round(state: dict, took: bool):
    attacker, defend = state["attacker"], defender(state)
    if took:
        state["hands"][str(defend)] += [c for pair in state["table"] for c in pair if c is not None]
    state["table"], state["taking"] = [], False
    for uid in (attacker, defend):
        hand = state["hands"][str(uid)]
        while len(hand) < 6 and state["deck"]:
            hand.append(state["deck"].pop(0))
    if not took:
        state["attacker"] = defend
    if not state["deck"]:
        empty = [uid for uid in state["players"] if not state["hands"][str(uid)]]
        if empty:
            state["status"] = "over"
            state["winner"] = empty[0] if len(empty) == 1 else None


def resolve(state: dict):
    """Заканчивает раунд сам, когда подкинуть уже нечего."""
    if not state["table"] or any(can_attack(state, c) for c in state["hands"][str(state["attacker"])]):
        return
    if state["taking"]:
        end_round(state, took=True)
        state["note"] = "Карты взяты."
    elif not unbeaten(state):
        end_round(state, took=False)
        state["note"] = "Бито."


def play(state: dict, uid: int, action: str) -> str | None:
    """action: номер карты, "done" (бито / готово) или "take". Возвращает текст ошибки."""
    attacking = uid == state["attacker"]
    hand = state["hands"][str(uid)]
    if action == "take":
        if attacking or state["taking"] or not unbeaten(state):
            return "Сейчас нельзя взять"
        state["taking"] = True
        state["note"] = "Защищающийся берёт, можно подкинуть."
    elif action == "done":
        if not attacking or not state["table"] or (unbeaten(state) and not state["taking"]):
            return "Сейчас нельзя"
        took = state["taking"]
        end_round(state, took)
        state["note"] = "Карты взяты." if took else "Бито."
    else:
        card = int(action)
        if card not in hand:
            return "Этой карты у тебя нет"
        if attacking:
            if not can_attack(state, card):
                return "Эту карту сейчас нельзя подкинуть"
            hand.remove(card)
            state["table"].append([card, None])
        else:
            if state["taking"]:
                return "Ты уже берёшь"
            target = next((i for i in unbeaten(state)
                           if beats(card, state["table"][i][0], state["trump_card"] // 9)), None)
            if target is None:
                return "Этой картой не отбиться"
            hand.remove(card)
            state["table"][target][1] = card
        state["note"] = ""
    resolve(state)
    return None


def waiting_for(state: dict) -> int:
    """Чей сейчас ход."""
    if unbeaten(state) and not state["taking"]:
        return defender(state)
    return state["attacker"]


# ====================== ИНТЕРФЕЙС ======================

def render(match: dict, viewer: int):
    state = match["state"]
    p1, p2 = state["players"]
    foe = p2 if viewer == p1 else p1
    trump = state["trump_card"] // 9
    hand = sorted(state["hands"][str(viewer)], key=lambda c: (c // 9 == trump, c % 9, c // 9))
    table = "\n".join(
        f"{name(a)} ← {name(d)}" if d is not None else f"{name(a)} ← ❔" for a, d in state["table"]
    ) or "пусто"
    attacking = viewer == state["attacker"]
    lines = [
        f"🃏 <b>Дурак</b> — ставка {match['stake']}💰",
        f"Козырь: <b>{name(state['trump_card'])}</b> | В колоде: {len(state['deck'])}",
        f"Соперник: {escape(state['names'][str(foe)])} — карт: {len(state['hands'][str(foe)])}",
        f"\n<b>Стол:</b>\n{table}",
        f"\nТы {'ходишь' if attacking else 'отбиваешься'}. Карт: {len(hand)}",
    ]
    if state["note"]:
        lines.append(state["note"])
    lines.append("👉 <b>Твой ход</b>" if waiting_for(state) == viewer else "⏳ Ход соперника")

    action = f"dk:{match['id']}:"
    cards = [(name(c), f"{action}{c}") for c in hand]
    rows = [cards[i:i + 4] for i in range(0, len(cards), 4)]
    if attacking and state["table"] and (state["taking"] or not unbeaten(state)):
        rows.append([("✅ Готово, пусть берёт" if state["taking"] else "✅ Бито", action + "done")])
    if not attacking and unbeaten(state) and not state["taking"]:
        rows.append([("📥 Беру", action + "take")])
    tail = [("🏳️ Сдаться", action + "giveup")]
    if waiting_for(state) != viewer:
        tail.append(("⏰ Не ходит", action + "idle"))
    rows.append(tail)
    return "\n".join(lines), kb(*rows)


async def finish_game(bot: Bot, match: dict, winner: int | None, reason: str, actor=None):
    stake = match["stake"]
    if winner:
        payouts = {winner: stake * 2}
    else:
        payouts = {match["p1"]: stake, match["p2"]: stake}
    if not await matches.finish(match["id"], payouts):
        return

    def result(user_id):
        if not winner:
            head = "🤝 <b>Ничья</b>, ставки возвращены"
        elif user_id == winner:
            head = f"🏆 <b>Ты победил!</b> +{stake * 2}💰"
        else:
            head = f"🤡 <b>Ты остался в дураках</b> -{stake}💰"
        return f"🃏 {head}\n{reason}", None

    await board.show(bot, match, result, actor)


async def start_game(bot: Bot, match: dict, joiner: int, callback: CallbackQuery) -> bool:
    state = deal(match["p1"], joiner)
    state["names"] = {str(u): await player_name(u) for u in (match["p1"], joiner)}
    state["msg"] = match["state"].get("msg", {})
    match["state"] = state
    if not await matches.join(match, joiner):
        await callback.answer("Мало золота для этой ставки!", show_alert=True)
        return False
    await board.show(bot, match, lambda u: render(match, u), callback)
    await matches.save(match)
    return True


async def player_name(user_id: int) -> str:
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT name FROM users WHERE user_id=?", (user_id,)) as cur:
            row = await cur.fetchone()
    return (row and row[0]) or "Игрок"


def pending_kb(match_id: int):
    return kb([("❌ Отменить стол", f"dk:{match_id}:cancel")])


@router.callback_query(F.data == "cas_durak")
async def durak_menu(callback: CallbackQuery):
    uid = callback.from_user.id
    match = await matches.find("durak", uid)
    if match and match["state"]["status"] == "active":
        async with matches.locks[match["id"]]:
            match = await matches.load(match["id"])
            if match:
                await board.resend(callback.message, uid, match, render(match, uid))
    elif match:
        await callback.message.answer("Твой стол ждёт соперника.", reply_markup=pending_kb(match["id"]))
    else:
        await callback.message.answer(
            "🃏 <b>Дурак</b> — подкидной на двоих, 36 карт.",
            reply_markup=kb(
                [("🪑 Открыть стол для всех", "durak_open")],
                [("✉️ Позвать по ID", "durak_invite")],
                [("🔎 Найти стол", "durak_list")],
            ),
            parse_mode="HTML",
        )
    await callback.answer()


@router.callback_query(F.data.in_({"durak_open", "durak_invite"}))
async def durak_new(callback: CallbackQuery, state: FSMContext):
    if not await balances(callback.from_user.id):
        return await callback.answer("Сначала /start", show_alert=True)
    await state.update_data(durak_invite=callback.data == "durak_invite")
    await state.set_state(Game.durak_stake)
    await callback.message.answer(f"Ставка? Напиши 0 (без денег) или {MIN_BET}–{MAX_BET}:")
    await callback.answer()


async def open_table(message: Message, uid: int, target: int | None, stake: int):
    if await matches.find("durak", uid):
        await message.answer("У тебя уже есть стол или партия.")
        return None
    match = await matches.create("durak", uid, target, stake, {"status": "pending"})
    if not match:
        await message.answer("Мало золота для такой ставки.")
    return match


@router.message(Game.durak_stake)
async def durak_stake(message: Message, state: FSMContext):
    text = (message.text or "").strip()
    stake = 0 if text == "0" else parse_amount(text)
    if stake is None or (stake and not MIN_BET <= stake <= MAX_BET):
        return await message.answer(f"Напиши 0 или число от {MIN_BET} до {MAX_BET}.")
    if (await state.get_data()).get("durak_invite"):
        await state.update_data(durak_stake=stake)
        await state.set_state(Game.durak_id)
        return await message.answer("Введи ID соперника:")
    await state.set_state(None)
    match = await open_table(message, message.from_user.id, None, stake)
    if match:
        await message.answer(
            "🪑 Стол открыт. Соперник найдёт его в Казино → Дурак → Найти стол.",
            reply_markup=pending_kb(match["id"]),
        )


@router.message(Game.durak_id)
async def durak_invite(message: Message, state: FSMContext, bot: Bot):
    uid = message.from_user.id
    target = parse_amount(message.text)
    if not target:
        return await message.answer("Нужен числовой ID.")
    await state.set_state(None)
    if target == uid or not await balances(target):
        return await message.answer("Игрок не найден.")
    stake = (await state.get_data()).get("durak_stake", 0)
    match = await open_table(message, uid, target, stake)
    if not match:
        return
    try:
        await bot.send_message(
            target,
            f"🃏 {escape(await player_name(uid))} зовёт тебя в дурака. Ставка {stake}💰",
            reply_markup=kb([("✅ Играть", f"dk:{match['id']}:join")], [("❌ Отклонить", f"dk:{match['id']}:decline")]),
            parse_mode="HTML",
        )
    except TelegramAPIError:
        await matches.finish(match["id"], {uid: stake})
        return await message.answer("Не удалось отправить приглашение (игрок заблокировал бота?)")
    await message.answer("Приглашение отправлено!", reply_markup=pending_kb(match["id"]))


@router.callback_query(F.data == "durak_list")
async def durak_list(callback: CallbackQuery):
    rows = []
    for match in await matches.open_tables("durak"):
        if match["p1"] != callback.from_user.id:
            rows.append([(f"{await player_name(match['p1'])} — {match['stake']}💰", f"dk:{match['id']}:join")])
    if rows:
        await callback.message.answer("Открытые столы:", reply_markup=kb(*rows))
    else:
        await callback.message.answer("Открытых столов пока нет.")
    await callback.answer()


@router.callback_query(F.data.startswith("dk:"))
async def durak_action(callback: CallbackQuery, bot: Bot):
    _, raw_id, action = callback.data.split(":")
    uid = callback.from_user.id
    async with matches.locks[int(raw_id)]:
        match = await matches.load(int(raw_id))
        if not match or match["kind"] != "durak":
            return await callback.answer("Этой партии уже нет", show_alert=True)
        state = match["state"]

        if state["status"] == "pending":
            owner, invited = match["p1"], match["p2"]
            if action == "cancel" and uid == owner:
                await matches.finish(match["id"], {owner: match["stake"]})
                await callback.message.edit_text("Стол убран, ставка возвращена.")
            elif action == "decline" and uid == invited:
                await matches.finish(match["id"], {owner: match["stake"]})
                await callback.message.edit_text("Приглашение отклонено.")
                try:
                    await bot.send_message(owner, "❌ Приглашение в дурака отклонили, ставка возвращена.")
                except TelegramAPIError:
                    pass
            elif action == "join" and uid != owner and invited in (None, uid):
                if not await balances(uid):
                    return await callback.answer("Сначала /start", show_alert=True)
                if await matches.find("durak", uid):
                    return await callback.answer("Сначала закончи свою партию или убери стол", show_alert=True)
                if not await start_game(bot, match, uid, callback):
                    return
            else:
                return await callback.answer("Это действие тебе недоступно")
            return await callback.answer()

        if uid not in state["players"]:
            return await callback.answer("Стол уже занят", show_alert=True)
        foe = match["p2"] if uid == match["p1"] else match["p1"]
        if action == "giveup":
            await finish_game(bot, match, foe, "Партия окончена сдачей.", callback)
        elif action == "idle":
            if waiting_for(state) == uid:
                return await callback.answer("Сейчас твой ход")
            left = int(IDLE_LIMIT - (time.time() - match["updated"]))
            if left > 0:
                return await callback.answer(f"Подожди ещё {left} сек.", show_alert=True)
            await finish_game(bot, match, uid, "Соперник не сделал ход за 5 минут.", callback)
        else:
            error = play(state, uid, action)
            if error:
                return await callback.answer(error)
            if state["status"] == "over":
                await finish_game(bot, match, state["winner"], "Карты закончились.", callback)
            else:
                await board.show(bot, match, lambda u: render(match, u), callback)
                await matches.save(match)
        await callback.answer()
