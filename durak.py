"""Подкидной дурак: от одного человека (с ботами) до 12 игроков, колода 36 карт."""
import asyncio
import random
import time
from html import escape

import aiosqlite
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, Message

import board
import cards
import matches
from economy import DB_NAME, MAX_BET, MIN_BET, balances, kb, parse_amount

IDLE_LIMIT = 300
MAX_PLAYERS = 12
LOG_LINES = 4
BOT_CHOICES = (1, 2, 3, 5)
RANKS = ["6", "7", "8", "9", "10", "J", "Q", "K", "A"]
SUITS = ["♠️", "♥️", "♦️", "♣️"]

router = Router()
# Один игрок не должен одновременно сесть за два стола
seat_lock = asyncio.Lock()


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


def deal(players: list[int], deck: list[int] | None = None, transfer: bool = False) -> dict:
    if deck is None:
        deck = random.sample(range(36), 36)
    trump = deck[-1] // 9
    # Больше шести игроков — раздаём поровну меньше карт
    size = min(6, 36 // len(players))
    hands = {str(uid): deck[i * size:i * size + size] for i, uid in enumerate(players)}
    # Первым ходит тот, у кого младший козырь
    trumps = [(card, uid) for uid in players for card in hands[str(uid)] if card // 9 == trump]
    attacker = min(trumps)[1] if trumps else players[0]
    state = {"status": "active", "players": list(players), "deck": deck[len(players) * size:], "size": size,
             "trump_card": deck[-1], "hands": hands, "attacker": attacker, "table": [], "taking": False,
             "transfer": transfer, "passed": [], "out": [], "discard": 0, "round": 1, "log": [], "fool": None}
    state["defender"] = next_after(state, attacker)
    return state


def upgrade(state: dict):
    """Партии на двоих, начатые до появления общего стола."""
    for key, value in (("passed", []), ("out", []), ("discard", 0), ("round", 1), ("log", []), ("fool", None), ("size", 6), ("transfer", False)):
        state.setdefault(key, value)
    state.setdefault("defender", next_after(state, state["attacker"]))


def active(state: dict) -> list[int]:
    return [uid for uid in state["players"] if uid not in state["out"]]


def clockwise(state: dict, start: int) -> list[int]:
    """Все игроки по кругу, начиная со start."""
    i = state["players"].index(start)
    return state["players"][i:] + state["players"][:i]


def next_after(state: dict, uid: int) -> int:
    return next(u for u in clockwise(state, uid)[1:] if u not in state.get("out", []))


def unbeaten(state: dict) -> list[int]:
    return [i for i, (_, d) in enumerate(state["table"]) if d is None]


def table_limit(state: dict) -> int:
    """Пока не было ни одного «бито», на стол кладут не больше пяти карт."""
    return 6 if state["discard"] else 5


def can_transfer(state: dict, uid: int, card: int) -> bool:
    """Перевод: ничего ещё не отбито, карта того же достоинства, следующему хватает карт."""
    table = state["table"]
    if not state["transfer"] or uid != state["defender"] or state["taking"] or not table:
        return False
    if any(d is not None for _, d in table) or card % 9 != table[0][0] % 9:
        return False
    return len(table) < min(table_limit(state), len(state["hands"][str(next_after(state, uid))]))


def transfer(state: dict, uid: int, card: int):
    log(state, uid, f"переводит {name(card)}")
    state["hands"][str(uid)].remove(card)
    state["table"].append([card, None])
    state["defender"] = next_after(state, uid)
    if state["defender"] == state["attacker"]:
        state["attacker"] = uid
    state["passed"] = []


def can_attack(state: dict, uid: int, card: int) -> bool:
    table = state["table"]
    if uid == state["defender"] or uid in state["out"]:
        return False
    if not table:
        return uid == state["attacker"]
    if len(table) >= table_limit(state) or len(unbeaten(state)) >= len(state["hands"][str(state["defender"])]):
        return False
    return card % 9 in {c % 9 for pair in table for c in pair if c is not None}


def throwers(state: dict) -> list[int]:
    """Кто ещё может подкинуть и не сказал «пас»."""
    return [uid for uid in active(state)
            if uid not in state["passed"] and any(can_attack(state, uid, c) for c in state["hands"][str(uid)])]


def waiting_for(state: dict) -> list[int]:
    """От кого сейчас ждут действия."""
    if state["status"] != "active":
        return []
    if not state["table"]:
        return [state["attacker"]]
    if unbeaten(state) and not state["taking"]:
        return [state["defender"]]
    return throwers(state)


def log(state: dict, uid: int | None, text: str):
    state["log"] = (state["log"] + [[uid, text]])[-LOG_LINES:]


def end_round(state: dict):
    took, defend = state["taking"], state["defender"]
    cards = [c for pair in state["table"] for c in pair if c is not None]
    if took:
        state["hands"][str(defend)] += cards
        log(state, defend, f"забирает карты ({len(cards)})")
    else:
        state["discard"] += len(cards)
        log(state, None, f"✅ Бито ({len(cards)})")
    state["table"], state["taking"], state["passed"] = [], False, []
    state["round"] += 1

    # Добирают: атаковавший, остальные по кругу, защищавшийся последним
    order = [u for u in clockwise(state, state["attacker"]) if u != defend and u not in state["out"]] + [defend]
    for uid in order:
        hand = state["hands"][str(uid)]
        while len(hand) < state["size"] and state["deck"]:
            hand.append(state["deck"].pop(0))

    if not state["deck"]:
        for uid in order:
            if not state["hands"][str(uid)]:
                state["out"].append(uid)
                log(state, uid, "выходит из игры 🏁")
    left = active(state)
    if len(left) < 2:
        state["status"] = "over"
        state["fool"] = left[0] if left else None
        return
    state["attacker"] = defend if not took and defend in left else next_after(state, defend)
    state["defender"] = next_after(state, state["attacker"])


def resolve(state: dict):
    """Заканчивает раунд сам, когда подкинуть уже некому."""
    if state["table"] and (state["taking"] or not unbeaten(state)) and not throwers(state):
        end_round(state)


def play(state: dict, uid: int, action: str) -> str | None:
    """action: номер карты, "tr<номер>" (перевод), "done" (пас / бито) или "take". Возвращает текст ошибки."""
    if uid in state["out"]:
        return "Ты уже вышел из партии"
    hand = state["hands"][str(uid)]
    if action.startswith("tr"):
        card = int(action[2:])
        if card not in hand or not can_transfer(state, uid, card):
            return "Сейчас перевести нельзя"
        transfer(state, uid, card)
    elif action == "take":
        if uid != state["defender"] or state["taking"] or not unbeaten(state):
            return "Сейчас нельзя взять"
        state["taking"], state["passed"] = True, []
        log(state, uid, "берёт, можно подкинуть")
    elif action == "done":
        if uid not in throwers(state) or not state["table"] or (unbeaten(state) and not state["taking"]):
            return "Сейчас нельзя"
        state["passed"].append(uid)
        log(state, uid, "пас")
    else:
        card = int(action)
        if card not in hand:
            return "Этой карты у тебя нет"
        if uid != state["defender"]:
            if not can_attack(state, uid, card):
                return "Эту карту сейчас нельзя подкинуть"
            log(state, uid, f"{'подкидывает' if state['table'] else 'ходит'} {name(card)}")
            hand.remove(card)
            state["table"].append([card, None])
        else:
            if state["taking"]:
                return "Ты уже берёшь"
            target = next((i for i in unbeaten(state)
                           if beats(card, state["table"][i][0], state["trump_card"] // 9)), None)
            if target is None:
                if can_transfer(state, uid, card):
                    transfer(state, uid, card)
                    resolve(state)
                    return None
                return "Этой картой не отбиться"
            log(state, uid, f"бьёт {name(state['table'][target][0])} картой {name(card)}")
            hand.remove(card)
            state["table"][target][1] = card
        state["passed"] = []
    resolve(state)
    return None


# ====================== БОТЫ ======================

def is_bot(uid: int) -> bool:
    return uid < 0


def bot_action(state: dict, uid: int) -> str:
    """Бот ходит младшей картой и бережёт козыри."""
    trump = state["trump_card"] // 9
    hand = sorted(state["hands"][str(uid)], key=lambda c: (c // 9 == trump, c % 9))
    if uid == state["defender"]:
        for card in hand:
            if card // 9 != trump and can_transfer(state, uid, card):
                return f"tr{card}"
        for i in unbeaten(state):
            for card in hand:
                if beats(card, state["table"][i][0], trump):
                    return str(card)
        return "take"
    for card in hand:
        # Козыри и старшие карты подкидывать жалко, пока колода не кончилась
        if can_attack(state, uid, card) and (
                not state["table"] or not state["deck"] or (card // 9 != trump and card % 9 < 6)):
            return str(card)
    return "done"


def run_bots(state: dict):
    """Боты делают все свои ходы, пока очередь не дойдёт до людей."""
    for _ in range(3000):
        bots = [u for u in waiting_for(state) if is_bot(u)]
        if not bots:
            return
        play(state, bots[0], bot_action(state, bots[0]))


def add_bot(table: dict):
    uid = min([0] + table["players"]) - 1
    table["players"].append(uid)
    table["names"][str(uid)] = f"🤖 Бот {-uid}"


def payouts(players: list[int], out: list[int], fool: int | None, stake: int) -> dict[int, int]:
    """Банк делят все, кроме дурака; остаток от деления — вышедшему первым."""
    if not fool:
        return {uid: stake for uid in players}
    winners = [u for u in out if u != fool] + [u for u in players if u != fool and u not in out]
    share, rest = divmod(stake * len(players), len(winners))
    return {uid: share + (rest if i == 0 else 0) for i, uid in enumerate(winners)}


# ====================== ИНТЕРФЕЙС ======================

RULES = (
    "📖 <b>Подкидной дурак, 36 карт, до 12 мест</b>\n\n"
    "• До 6 игроков раздаётся по 6 карт, дальше поровну меньше.\n"
    "• Боты садятся только за столы без ставки.\n"
    "• <b>Переводной:</b> пока ничего не отбито, положи карту того же достоинства — "
    "отбиваться будет следующий, если у него хватает карт.\n"
    "• До первого «бито» на стол кладут не больше 5 карт.\n"
    "• Первым ходит тот, у кого младший козырь. Отбивается следующий по кругу.\n"
    "• Карту бьют старшей той же масти или козырем.\n"
    "• Подкидывать могут все, кроме отбивающегося: только достоинства, которые уже на столе. "
    "Не больше 6 карт и не больше, чем осталось у отбивающегося.\n"
    "• «Пас» — больше не подкидываю. Когда все спасовали, раунд закрывается.\n"
    "• Отбился — ходишь следующим. Взял — пропускаешь ход.\n"
    "• Колода кончилась, карт нет — ты вышел. Последний с картами — дурак.\n"
    "• Дурак теряет ставку, остальные делят весь банк поровну.\n"
    "• Не ходишь 5 минут — соперники могут засчитать поражение или пас."
)


def mode_name(state: dict) -> str:
    return "Переводной" if state.get("transfer") else "Подкидной"


def person(state: dict, uid: int) -> str:
    return escape(state["names"].get(str(uid), "Игрок")[:16])


def render(match: dict, viewer: int):
    state = match["state"]
    trump = state["trump_card"] // 9
    hand = sorted(state["hands"][str(viewer)], key=lambda c: (c // 9 == trump, c // 9, c % 9))
    waiting = waiting_for(state)
    lines = [
        f"🃏 <b>{mode_name(state)} дурак</b> · стол №{match['id']} · раунд {state['round']}",
        f"💰 Ставка {match['stake']} · банк {match['stake'] * len(state['players'])}",
        f"Козырь: <b>{name(state['trump_card'])}</b> · колода: {len(state['deck'])} · бито: {state['discard']}",
        "",
    ]
    for number, uid in enumerate(state["players"], 1):
        you = " (ты)" if uid == viewer else ""
        if uid in state["out"]:
            lines.append(f"🏁 #{number} {person(state, uid)}{you} — вышел {state['out'].index(uid) + 1}-м")
            continue
        role = "⚔️" if uid == state["attacker"] else "🛡" if uid == state["defender"] else "▫️"
        mark = " · пас" if uid in state["passed"] else " · ⏳" if uid in waiting else ""
        lines.append(f"{role} #{number} {person(state, uid)}{you} — 🂠 {len(state['hands'][str(uid)])}{mark}")

    if state["log"]:
        lines.append("\n<b>Последние ходы:</b>")
        lines += [f"• {person(state, uid) + ': ' if uid else ''}{text}" for uid, text in state["log"]]

    action = f"dk:{match['id']}:"
    rows = []
    if viewer in state["out"]:
        lines.append("\n🏁 Ты вышел и уже не дурак. Ждём конца партии.")
    else:
        if viewer == state["defender"]:
            role = "Ты берёшь" if state["taking"] else "Ты отбиваешься"
        elif viewer == state["attacker"]:
            role = "Ты ходишь"
        else:
            role = "Ты можешь подкидывать"
        lines.append(f"\n{role}. Карт: {len(hand)}, ★ — козыри.")
        lines.append("👉 <b>Твой ход</b>" if viewer in waiting else
                     "⏳ Ждём: " + ", ".join(person(state, u) for u in waiting))
        buttons = [(("★ " if c // 9 == trump else "") + name(c), f"{action}{c}") for c in hand]
        rows = [buttons[i:i + 4] for i in range(0, len(buttons), 4)]
        done = f"{action}done{state['round']}"
        moves = [(f"🔁 Перевести {name(c)}", f"{action}tr{c}") for c in hand if can_transfer(state, viewer, c)]
        rows += [moves[i:i + 2] for i in range(0, len(moves), 2)]
        if viewer == state["defender"]:
            if unbeaten(state) and not state["taking"]:
                rows.append([("📥 Беру", action + "take")])
        elif state["table"] and viewer in waiting:
            label = "✋ Пас, пусть берёт" if state["taking"] else "✅ Бито / пас"
            rows.append([(label, done)])
    tail = [("📖 Правила", "durak_rules")]
    if viewer not in state["out"]:
        tail.append(("🏳️ Сдаться", action + "giveup"))
    if viewer not in waiting:
        tail.append(("⏰ Не ходит", action + "idle"))
    rows.append(tail)

    others = [(n, len(state["hands"][str(u)]),
               "attack" if u == state["attacker"] else "defend" if u == state["defender"] else "")
              for n, u in enumerate(state["players"], 1) if u != viewer and u not in state["out"]]
    playable = set()
    if viewer in waiting or (viewer != state["defender"] and state["table"]):
        for card in hand:
            if viewer == state["defender"]:
                if can_transfer(state, viewer, card) or any(beats(card, state["table"][i][0], trump) for i in unbeaten(state)):
                    playable.add(card)
            elif can_attack(state, viewer, card):
                playable.add(card)
    image = cards.table(state["trump_card"], len(state["deck"]), state["discard"], others,
                        state["table"], hand, playable)
    return "\n".join(lines), kb(*rows), image


def lobby(match: dict, viewer: int):
    state = match["state"]
    players, stake = state["players"], match["stake"]
    lines = [
        f"🪑 <b>{mode_name(state)} дурак</b> · стол №{match['id']} · {'закрытый' if state['private'] else 'открытый'}",
        f"💰 Ставка {stake} · банк {stake * len(players)}",
        f"\n<b>За столом {len(players)}/{MAX_PLAYERS}:</b>",
    ]
    lines += [f"{i}. {person(state, u)}{' 👑' if u == match['p1'] else ''}{' (ты)' if u == viewer else ''}"
              for i, u in enumerate(players, 1)]
    action = f"dk:{match['id']}:"
    if viewer == match["p1"]:
        lines.append("\nЖми «Начать», когда все сели (минимум 2)." if len(players) > 1
                     else "\nЖдём игроков.")
        rows = [[("✉️ Позвать по ID", action + "invite")], [("❌ Отменить стол", action + "cancel")]]
        if len(players) > 1:
            rows.insert(0, [("▶️ Начать игру", action + "start")])
        if not stake:
            bots = []
            if len(players) < MAX_PLAYERS:
                bots.append(("🤖 Добавить бота", action + "addbot"))
            if any(map(is_bot, players)):
                bots.append(("➖ Убрать бота", action + "delbot"))
            if bots:
                rows.insert(-1, bots)
    else:
        lines.append("\nЖдём, когда хозяин стола начнёт.")
        rows = [[("🚪 Встать из-за стола", action + "leave")]]
    if viewer == match["p1"]:
        other = "подкидной" if state.get("transfer") else "переводной"
        rows.append([(f"🔁 Сменить на {other}", action + "mode")])
    rows.append([("🔄 Обновить", action + "refresh"), ("📖 Правила", "durak_rules")])
    return "\n".join(lines), kb(*rows)


def view(match: dict, viewer: int):
    return (lobby if match["state"]["status"] == "pending" else render)(match, viewer)


async def player_name(user_id: int) -> str:
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT name FROM users WHERE user_id=?", (user_id,)) as cur:
            row = await cur.fetchone()
    return (row and row[0]) or "Игрок"


async def load(match_id: int) -> dict | None:
    match = await matches.load(match_id)
    if not match or match["kind"] != "durak":
        return None
    state = match["state"]
    if state["status"] == "pending" and "players" not in state:
        # Стол, открытый до появления общего стола: p2 — приглашённый
        state.update(players=[match["p1"]], invited=[match["p2"]] if match["p2"] else [],
                     private=bool(match["p2"]), names={str(match["p1"]): await player_name(match["p1"])})
    elif state["status"] == "active":
        upgrade(state)
    return match


async def my_match(user_id: int) -> dict | None:
    """Стол, за которым игрок сидит и ещё не вышел."""
    for match in await matches.all_of("durak"):
        state = match["state"]
        if user_id in state.get("players", [match["p1"]]) and user_id not in state.get("out", []):
            return match
    return None


async def finish_game(bot: Bot, match: dict, fool: int | None, reason: str, actor=None):
    state, stake = match["state"], match["stake"]
    players = state["players"]
    paid = payouts(players, state["out"], fool, stake)
    # Партии с ботами в статистику не идут
    stats = {} if any(map(is_bot, players)) else {uid: (uid == fool, fool is None) for uid in players}
    if not await matches.finish(match["id"], paid, durak=stats):
        return

    places = [u for u in state["out"] if u != fool] + [u for u in players if u != fool and u not in state["out"]]

    def result(user_id):
        if not fool:
            head = "🤝 <b>Ничья</b>, ставки возвращены"
        elif user_id == fool:
            head = f"🤡 <b>Ты остался в дураках</b> -{stake}💰"
        else:
            head = f"🏆 <b>Ты не дурак!</b> +{paid[user_id]}💰"
        lines = [f"🃏 {head}", escape(reason)]
        if fool and len(players) > 2:
            lines.append("")
            lines += [f"{i}. {person(state, u)} +{paid[u]}💰" for i, u in enumerate(places, 1)]
            lines.append(f"🤡 {person(state, fool)}")
        return "\n".join(lines), kb([("🃏 Ещё партию", "cas_durak")])

    await board.show(bot, match, result, actor)


async def publish(bot: Bot, match: dict, before: list[int], actor=None):
    """Новое сообщение получают только те, чей ход наступил; у остальных стол обновляется молча."""
    notify = set(waiting_for(match["state"])) - set(before)
    quiet = set(match["state"]["players"]) - notify
    await board.show(bot, match, lambda u: render(match, u), actor, quiet=quiet)
    await matches.save(match)


async def show_lobby(bot: Bot, match: dict, actor=None):
    await board.show(bot, match, lambda u: lobby(match, u), actor, quiet=set(match["state"]["players"]))
    await matches.save(match)


async def start_game(bot: Bot, match: dict, actor: CallbackQuery | None):
    old = match["state"]
    state = deal(old["players"], transfer=old.get("transfer", False))
    state["names"], state["msg"] = old["names"], old.get("msg", {})
    state["photos"] = old.get("photos", [])
    match["state"] = state
    log(state, state["attacker"], "начинает (младший козырь)")
    run_bots(state)
    await board.show(bot, match, lambda u: render(match, u), actor)
    await matches.save(match)


# ====================== МЕНЮ И СТОЛЫ ======================

@router.callback_query(F.data == "cas_durak")
async def durak_menu(callback: CallbackQuery):
    uid = callback.from_user.id
    found = await my_match(uid)
    if found:
        async with matches.locks[found["id"]]:
            match = await load(found["id"])
            if match:
                await board.resend(callback.message, uid, match, view(match, uid))
    else:
        games, fools, draws = await matches.durak_stats(uid)
        await callback.message.answer_photo(
            BufferedInputFile(cards.banner(), "durak.png"),
            caption=f"🃏 <b>Дурак</b> — подкидной и переводной, 36 карт. Играй с людьми или ботами, до {MAX_PLAYERS} мест.\n\n"
            f"📊 Партий: {games} · побед: {games - fools - draws} · в дураках: {fools} · ничьих: {draws}",
            reply_markup=kb(
                [("🤖 Играть с ботами", "durak_bots")],
                [("🪑 Открыть стол для всех", "durak_open")],
                [("🔒 Стол по приглашениям", "durak_invite")],
                [("🔎 Найти стол", "durak_list")],
                [("📖 Правила", "durak_rules")],
            ),
            parse_mode="HTML",
        )
    await callback.answer()


@router.callback_query(F.data == "durak_bots")
async def durak_bots(callback: CallbackQuery):
    rows = []
    for mode, title in ((0, "Подкидной"), (1, "Переводной")):
        rows.append([(f"{title} ↓", "durak_rules")])
        rows.append([(f"{n} 🤖", f"durak_bots_{mode}_{n}") for n in BOT_CHOICES])
    await callback.message.answer("Режим и сколько ботов? Игра без ставки.", reply_markup=kb(*rows))
    await callback.answer()


@router.callback_query(F.data.startswith("durak_bots_"))
async def durak_bots_start(callback: CallbackQuery, bot: Bot):
    uid = callback.from_user.id
    mode, count = map(int, callback.data.split("_")[2:])
    if count not in BOT_CHOICES:
        return await callback.answer()
    if not await balances(uid):
        return await callback.answer("Сначала /start", show_alert=True)
    async with seat_lock:
        if await my_match(uid):
            return await callback.answer("Ты уже сидишь за столом: открой «Дурак»", show_alert=True)
        table = {"status": "pending", "players": [uid], "invited": [], "private": True, "transfer": bool(mode),
                 "names": {str(uid): await player_name(uid)}}
        for _ in range(count):
            add_bot(table)
        match = await matches.create("durak", uid, None, 0, table)
    async with matches.locks[match["id"]]:
        await start_game(bot, match, callback)
    await callback.answer()


@router.callback_query(F.data == "durak_rules")
async def durak_rules(callback: CallbackQuery):
    await callback.message.answer(RULES, parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data.in_({"durak_open", "durak_invite"}))
async def durak_new(callback: CallbackQuery, state: FSMContext):
    if not await balances(callback.from_user.id):
        return await callback.answer("Сначала /start", show_alert=True)
    await state.update_data(durak_private=callback.data == "durak_invite")
    await state.set_state(Game.durak_stake)
    await callback.message.answer(f"Ставка с каждого? Напиши 0 (без денег) или {MIN_BET}–{MAX_BET}:")
    await callback.answer()


@router.message(Game.durak_stake)
async def durak_stake(message: Message, state: FSMContext):
    text = (message.text or "").strip()
    stake = 0 if text == "0" else parse_amount(text)
    if stake is None or (stake and not MIN_BET <= stake <= MAX_BET):
        return await message.answer(f"Напиши 0 или число от {MIN_BET} до {MAX_BET}.")
    private = (await state.get_data()).get("durak_private", False)
    await state.set_state(None)
    uid = message.from_user.id
    async with seat_lock:
        if await my_match(uid):
            return await message.answer("Ты уже сидишь за столом.")
        table = {"status": "pending", "players": [uid], "invited": [], "private": private,
                 "names": {str(uid): await player_name(uid)}}
        match = await matches.create("durak", uid, None, stake, table)
    if not match:
        return await message.answer("Мало золота для такой ставки.")
    async with matches.locks[match["id"]]:
        await board.resend(message, uid, match, lobby(match, uid))


@router.message(Game.durak_id)
async def durak_send_invite(message: Message, state: FSMContext, bot: Bot):
    uid = message.from_user.id
    target = parse_amount(message.text)
    if not target:
        return await message.answer("Нужен числовой ID.")
    match_id = (await state.get_data()).get("durak_match")
    await state.set_state(None)
    if target == uid or not await balances(target):
        return await message.answer("Игрок не найден.")
    async with matches.locks[match_id or 0]:
        match = await load(match_id or 0)
        if not match or match["p1"] != uid or match["state"]["status"] != "pending":
            return await message.answer("Этот стол уже закрыт или игра началась.")
        table = match["state"]
        if target in table["players"]:
            return await message.answer("Этот игрок уже за столом.")
        if target not in table["invited"]:
            table["invited"].append(target)
            await matches.save(match)
    try:
        await bot.send_message(
            target,
            f"🃏 {person(table, uid)} зовёт тебя в дурака. Ставка {match['stake']}💰, "
            f"за столом {len(table['players'])}/{MAX_PLAYERS}.",
            reply_markup=kb([("✅ Сесть за стол", f"dk:{match['id']}:join")],
                            [("❌ Отклонить", f"dk:{match['id']}:decline")]),
            parse_mode="HTML",
        )
    except TelegramAPIError:
        return await message.answer("Не удалось отправить приглашение (игрок заблокировал бота?)")
    await message.answer("Приглашение отправлено. Чтобы позвать ещё, нажми «Позвать по ID» на столе.")


@router.callback_query(F.data == "durak_list")
async def durak_list(callback: CallbackQuery):
    rows = []
    for match in await matches.all_of("durak"):
        table = match["state"]
        if table["status"] != "pending" or table.get("private", bool(match["p2"])):
            continue
        players = table.get("players", [match["p1"]])
        if callback.from_user.id not in players and len(players) < MAX_PLAYERS:
            label = f"{await player_name(match['p1'])} — {match['stake']}💰 ({len(players)}/{MAX_PLAYERS})"
            rows.append([(label, f"dk:{match['id']}:join")])
    if rows:
        await callback.message.answer("Открытые столы:", reply_markup=kb(*rows[:10]))
    else:
        await callback.message.answer("Открытых столов пока нет.")
    await callback.answer()


async def lobby_action(callback: CallbackQuery, bot: Bot, state: FSMContext, match: dict, action: str):
    uid, owner, table = callback.from_user.id, match["p1"], match["state"]
    seated = uid in table["players"]
    if action == "join" and not seated:
        if table["private"] and uid not in table["invited"]:
            return await callback.answer("Это стол по приглашениям", show_alert=True)
        if len(table["players"]) >= MAX_PLAYERS:
            return await callback.answer("Все места заняты", show_alert=True)
        if not await balances(uid):
            return await callback.answer("Сначала /start", show_alert=True)
        async with seat_lock:
            if await my_match(uid):
                return await callback.answer("Сначала закончи свою партию или встань из-за стола", show_alert=True)
            table["players"].append(uid)
            table["names"][str(uid)] = await player_name(uid)
            table.setdefault("msg", {})[str(uid)] = callback.message.message_id
            if not await matches.seat(match, take_from=uid):
                return await callback.answer("Мало золота для этой ставки!", show_alert=True)
        if len(table["players"]) == MAX_PLAYERS:
            await start_game(bot, match, callback)
        else:
            await show_lobby(bot, match, callback)
    elif action == "leave" and seated and uid != owner:
        table["players"].remove(uid)
        table.get("msg", {}).pop(str(uid), None)
        await matches.seat(match, refund=uid)
        await callback.message.edit_text("Ты встал из-за стола, ставка возвращена.")
        await show_lobby(bot, match)
    elif action == "cancel" and uid == owner:
        if await matches.finish(match["id"], {u: match["stake"] for u in table["players"]}):
            await board.show(bot, match, lambda u: ("Стол убран, ставки возвращены.", None), callback,
                             quiet=set(table["players"]))
    elif action == "mode" and uid == owner:
        table["transfer"] = not table.get("transfer", False)
        await show_lobby(bot, match, callback)
    elif action == "addbot" and uid == owner and not match["stake"]:
        if len(table["players"]) >= MAX_PLAYERS:
            return await callback.answer("Все места заняты", show_alert=True)
        add_bot(table)
        await show_lobby(bot, match, callback)
    elif action == "delbot" and uid == owner and any(map(is_bot, table["players"])):
        table["players"].remove([u for u in table["players"] if is_bot(u)][-1])
        await show_lobby(bot, match, callback)
    elif action == "start" and uid == owner:
        if len(table["players"]) < 2:
            return await callback.answer("Нужен хотя бы ещё один игрок", show_alert=True)
        await start_game(bot, match, callback)
    elif action == "invite" and uid == owner:
        await state.update_data(durak_match=match["id"])
        await state.set_state(Game.durak_id)
        await callback.message.answer("Введи ID игрока (он виден в профиле):")
    elif action == "refresh" and seated:
        await show_lobby(bot, match, callback)
    elif action == "decline" and uid in table["invited"] and not seated:
        table["invited"].remove(uid)
        await matches.save(match)
        await callback.message.edit_text("Приглашение отклонено.")
        try:
            await bot.send_message(owner, f"❌ {await player_name(uid)} отклонил приглашение в дурака.")
        except TelegramAPIError:
            pass
    else:
        return await callback.answer("Это действие тебе недоступно")
    await callback.answer()


@router.callback_query(F.data.startswith("dk:"))
async def durak_action(callback: CallbackQuery, bot: Bot, state: FSMContext):
    _, raw_id, action = callback.data.split(":")
    uid = callback.from_user.id
    async with matches.locks[int(raw_id)]:
        match = await load(int(raw_id))
        if not match:
            return await callback.answer("Этой партии уже нет", show_alert=True)
        game = match["state"]
        if game["status"] == "pending":
            return await lobby_action(callback, bot, state, match, action)

        if uid not in game["players"]:
            return await callback.answer("Игра уже началась", show_alert=True)
        before = waiting_for(game)
        if action == "giveup":
            if uid in game["out"]:
                return await callback.answer("Ты уже вышел из партии")
            await finish_game(bot, match, uid, f"{game['names'][str(uid)]} сдаётся.", callback)
        elif action == "idle":
            if uid in before:
                return await callback.answer("Сейчас твой ход")
            left = int(IDLE_LIMIT - (time.time() - match["updated"]))
            if left > 0:
                return await callback.answer(f"Подожди ещё {left} сек.", show_alert=True)
            optional = game["table"] and (game["taking"] or not unbeaten(game))
            if optional and len(active(game)) > 2:
                # Молчащие подкидывающие не проигрывают: за них засчитывается пас
                game["passed"] += before
                for player in before:
                    log(game, player, "пас (не успел)")
                resolve(game)
                run_bots(game)
                if game["status"] == "over":
                    await finish_game(bot, match, game["fool"], "Карты закончились.", callback)
                else:
                    await publish(bot, match, before, callback)
            else:
                slow = before[0]
                await finish_game(bot, match, slow, f"{game['names'][str(slow)]} не ходит 5 минут.", callback)
        else:
            if action.startswith("done"):
                if action[4:] and action[4:] != str(game["round"]):
                    return await callback.answer("Этот раунд уже закончен")
                action = "done"
            error = play(game, uid, action)
            if error:
                return await callback.answer(error)
            run_bots(game)
            if game["status"] == "over":
                await finish_game(bot, match, game["fool"], "Карты закончились.", callback)
            else:
                await publish(bot, match, before, callback)
        await callback.answer()
