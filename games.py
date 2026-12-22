"""Блэкджек и орёл-решка."""
import random

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

import matches
from economy import MAX_BET, MIN_BET, balances, give_gold, kb, parse_amount, take_gold

router = Router()


class Game(StatesGroup):
    coin_bet = State()
    bj_bet = State()


def valid_bet(text: str) -> int | None:
    bet = parse_amount(text)
    return bet if bet and MIN_BET <= bet <= MAX_BET else None


# ====================== ОРЁЛ И РЕШКА ======================

COIN = {"eagle": "🦅 Орёл", "tails": "🪙 Решка"}
COIN_MULT = 1.95


def coin_kb():
    return kb([(name, f"coin_{key}") for key, name in COIN.items()])


@router.callback_query(F.data == "cas_coin")
async def coin_start(callback: CallbackQuery, state: FSMContext):
    await state.set_state(Game.coin_bet)
    await callback.message.answer(f"🪙 Напиши ставку ({MIN_BET}–{MAX_BET}). Выигрыш ×{COIN_MULT}:")
    await callback.answer()


@router.message(Game.coin_bet)
async def coin_bet(message: Message, state: FSMContext):
    bet = valid_bet(message.text)
    if not bet:
        return await message.answer(f"Ставка — число от {MIN_BET} до {MAX_BET}.")
    await state.set_state(None)
    await state.update_data(coin=bet)
    await message.answer(f"Ставка {bet}💰. Орёл или решка?", reply_markup=coin_kb())


@router.callback_query(F.data.in_({f"coin_{key}" for key in COIN}))
async def coin_flip(callback: CallbackQuery, state: FSMContext):
    bet = (await state.get_data()).get("coin")
    if not bet:
        return await callback.answer("Ставка устарела, сделай новую", show_alert=True)
    if not await take_gold(callback.from_user.id, bet):
        return await callback.answer("Мало золота!", show_alert=True)
    choice = callback.data[5:]
    side = random.choice(list(COIN))
    if side == choice:
        win = int(bet * COIN_MULT)
        await give_gold(callback.from_user.id, win)
        result = f"🎉 Выигрыш <b>{win}💰</b>"
    else:
        result = f"💸 Проигрыш {bet}💰"
    gold, _ = await balances(callback.from_user.id)
    await callback.message.edit_text(
        f"Выпало: <b>{COIN[side]}</b>\nТы ставил: {COIN[choice]}\n\n{result}\nНа руках: {gold}💰\n\n"
        f"Ещё раз с той же ставкой {bet}💰:",
        reply_markup=coin_kb(), parse_mode="HTML",
    )
    await callback.answer()


# ====================== БЛЭКДЖЕК ======================

RANKS = ["2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"]


def new_deck() -> list[str]:
    deck = [rank + suit for suit in "♠♥♦♣" for rank in RANKS]
    random.shuffle(deck)
    return deck


def score(hand: list[str]) -> int:
    total, aces = 0, 0
    for card in hand:
        rank = card[:-1]
        if rank == "A":
            total, aces = total + 11, aces + 1
        else:
            total += 10 if rank in ("J", "Q", "K") else int(rank)
    while total > 21 and aces:
        total, aces = total - 10, aces - 1
    return total


def table_text(match: dict, reveal: bool) -> str:
    state = match["state"]
    dealer = state["dealer"]
    shown = f"{' '.join(dealer)} = {score(dealer)}" if reveal else f"{dealer[0]} 🂠"
    return (
        f"🃏 <b>Блэкджек</b> — ставка {match['stake']}💰\n\n"
        f"Дилер: {shown}\n"
        f"Ты: {' '.join(state['player'])} = <b>{score(state['player'])}</b>"
    )


def bj_kb(match: dict):
    i = match["id"]
    rows = [[("➕ Ещё", f"bj:{i}:hit"), ("✋ Хватит", f"bj:{i}:stand")]]
    if len(match["state"]["player"]) == 2:
        rows.append([("✖️2 Удвоить", f"bj:{i}:double")])
    return kb(*rows)


async def settle(match: dict) -> str:
    """Дилер добирает до 17, партия закрывается, возвращает итоговый текст."""
    state = match["state"]
    player, dealer, bet = state["player"], state["dealer"], match["stake"]
    mine = score(player)
    natural = mine == 21 and len(player) == 2
    dealer_natural = score(dealer) == 21 and len(dealer) == 2
    if mine <= 21 and not natural:
        while score(dealer) < 17:
            dealer.append(state["deck"].pop())
    theirs = score(dealer)

    if mine > 21:
        payout, result = 0, "💥 Перебор"
    elif natural and not dealer_natural:
        payout, result = int(bet * 2.5), "🎉 Блэкджек!"
    elif dealer_natural and not natural:
        payout, result = 0, "💸 У дилера блэкджек"
    elif theirs > 21 or mine > theirs:
        payout, result = bet * 2, "🎉 Победа"
    elif mine == theirs:
        payout, result = bet, "🤝 Ничья, ставка возвращена"
    else:
        payout, result = 0, "💸 Дилер выиграл"

    user_id = match["p1"]
    await matches.finish(match["id"], {user_id: payout} if payout else None)
    gold, _ = await balances(user_id)
    money = f"+{payout}💰" if payout else f"-{bet}💰"
    return f"{table_text(match, reveal=True)}\n\n{result} ({money})\nНа руках: {gold}💰"


def again_kb():
    return kb([("🃏 Ещё партия", "cas_bj")])


@router.callback_query(F.data == "cas_bj")
async def bj_start(callback: CallbackQuery, state: FSMContext):
    match = await matches.find("bj", callback.from_user.id)
    if match:
        await callback.message.answer(table_text(match, False), reply_markup=bj_kb(match), parse_mode="HTML")
    else:
        await state.set_state(Game.bj_bet)
        await callback.message.answer(f"🃏 Напиши ставку ({MIN_BET}–{MAX_BET}):")
    await callback.answer()


@router.message(Game.bj_bet)
async def bj_bet(message: Message, state: FSMContext):
    bet = valid_bet(message.text)
    if not bet:
        return await message.answer(f"Ставка — число от {MIN_BET} до {MAX_BET}.")
    uid = message.from_user.id
    if await matches.find("bj", uid):
        await state.set_state(None)
        return await message.answer("Сначала доиграй прошлую партию: Казино → Блэкджек.")
    deck = new_deck()
    hands = {"player": [deck.pop(), deck.pop()], "dealer": [deck.pop(), deck.pop()], "deck": deck}
    match = await matches.create("bj", uid, None, bet, hands)
    if not match:
        return await message.answer("Мало золота. Напиши ставку меньше.")
    await state.set_state(None)
    if 21 in (score(hands["player"]), score(hands["dealer"])):
        return await message.answer(await settle(match), reply_markup=again_kb(), parse_mode="HTML")
    await message.answer(table_text(match, False), reply_markup=bj_kb(match), parse_mode="HTML")


@router.callback_query(F.data.startswith("bj:"))
async def bj_action(callback: CallbackQuery):
    _, raw_id, action = callback.data.split(":")
    match = await matches.load(int(raw_id))
    if not match or match["p1"] != callback.from_user.id or match["kind"] != "bj":
        return await callback.answer("Эта партия уже закончена")
    state = match["state"]
    if action == "double":
        if len(state["player"]) != 2:
            return await callback.answer("Удвоить можно только первым ходом")
        if not await matches.raise_stake(match, callback.from_user.id):
            return await callback.answer("Мало золота для удвоения!", show_alert=True)
    if action in ("hit", "double"):
        state["player"].append(state["deck"].pop())
    if action != "hit" or score(state["player"]) >= 21:
        await callback.message.edit_text(await settle(match), reply_markup=again_kb(), parse_mode="HTML")
    else:
        await matches.save(match)
        await callback.message.edit_text(table_text(match, False), reply_markup=bj_kb(match), parse_mode="HTML")
    await callback.answer()
