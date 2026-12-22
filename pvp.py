"""Пошаговые дуэли между игроками."""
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
from economy import DB_NAME, kb, parse_amount

PVP_BUTTON = "🗡️ PvP"
IDLE_LIMIT = 300   # секунд без хода до технической победы
MAX_HEALS = 3
HEAL_HP = 80
MAX_TURNS = 60

router = Router()
# Заполняется из bot.py: get_user, get_player_attack, get_player_defense
game = {}


class Game(StatesGroup):
    pvp_id = State()


def fighter(user: dict) -> dict:
    hp = user.get("max_hp") or 130
    return {"name": user.get("name") or "Рейдер", "level": user.get("level") or 1,
            "hp": hp, "max_hp": hp, "atk": game["attack"](user), "def": game["defense"](user),
            "heals": 0, "block": False}


def hp_bar(hp: int, max_hp: int) -> str:
    filled = -(-10 * hp // max_hp) if hp > 0 else 0
    return "🟩" * filled + "⬜" * (10 - filled)


def other(match: dict, user_id: int) -> int:
    return match["p2"] if user_id == match["p1"] else match["p1"]


def render(match: dict, viewer: int):
    state = match["state"]
    lines = ["⚔️ <b>Дуэль</b>"]
    for user_id in (viewer, other(match, viewer)):
        f = state["f"][str(user_id)]
        who = "Ты" if user_id == viewer else escape(f["name"])
        shield = " 🛡 в защите" if f["block"] else ""
        lines.append(
            f"\n<b>{who}</b> ({f['level']} ур.){shield}\n{hp_bar(f['hp'], f['max_hp'])}\n"
            f"❤️ {f['hp']}/{f['max_hp']}  ⚔️ {f['atk']}  🛡 {f['def']}  💊 {MAX_HEALS - f['heals']}"
        )
    if state["log"]:
        lines.append("\n📜 " + "\n".join(escape(line) for line in state["log"][-5:]))
    action = f"pv:{match['id']}:"
    if state["turn"] == viewer:
        lines.append("\n👉 <b>Твой ход</b>")
        markup = kb(
            [("⚔️ Удар", action + "hit"), ("💥 Сильный удар", action + "strong")],
            [("🛡 Защита", action + "block"), ("💊 Стимпак", action + "heal")],
            [("🏳️ Сдаться", action + "giveup")],
        )
    else:
        lines.append("\n⏳ Ход соперника")
        markup = kb([("⏰ Соперник не ходит", action + "idle")], [("🏳️ Сдаться", action + "giveup")])
    return "\n".join(lines), markup


def strike(state: dict, me: int, foe: int, strong: bool) -> str:
    a, d = state["f"][str(me)], state["f"][str(foe)]
    if strong and random.random() > 0.65:
        d["block"] = False
        return f"{a['name']}: сильный удар мимо!"
    damage = max(1, a["atk"] - d["def"] // 2 + random.randint(-7, 12))
    notes = []
    if strong:
        damage = int(damage * 1.8)
        notes.append("сильный удар")
    if random.random() < 0.1:
        damage = int(damage * 1.5)
        notes.append("крит")
    if d["block"]:
        damage = max(1, damage // 2)
        d["block"] = False
        notes.append("в блок")
    d["hp"] = max(0, d["hp"] - damage)
    note = f" ({', '.join(notes)})" if notes else ""
    return f"{a['name']} бьёт: -{damage} HP{note}"


async def end_duel(bot: Bot, match: dict, winner: int, reason: str, actor: CallbackQuery | None = None):
    loser = other(match, winner)
    loser_level = match["state"]["f"][str(loser)]["level"]
    reward = random.randint(100, 280) + loser_level * 15
    if not await matches.finish(match["id"], {winner: reward}, wins=winner, losses={loser: reward // 2}):
        return
    log = "\n".join(escape(line) for line in match["state"]["log"][-5:])

    def result(user_id):
        if user_id == winner:
            head = f"🏆 <b>Победа!</b>\n+{reward}💰"
        else:
            head = f"💀 <b>Поражение</b>\n-{reward // 2}💰"
        return f"{head}\n{reason}\n\n📜 {log}", None

    await board.show(bot, match, result, actor)


@router.message(F.text == PVP_BUTTON)
async def pvp_menu(message: Message, state: FSMContext, bot: Bot):
    uid = message.from_user.id
    if not await game["get_user"](uid):
        return await message.answer("Сначала /start")
    match = await matches.find("pvp", uid)
    if match and match["state"]["status"] == "active":
        async with matches.locks[match["id"]]:
            match = await matches.load(match["id"])
            if match:
                await board.resend(message, uid, match, render(match, uid))
        return
    if match:
        return await message.answer(
            "Твой вызов ещё ждёт ответа.", reply_markup=kb([("❌ Отменить вызов", f"pv:{match['id']}:cancel")])
        )
    await state.set_state(Game.pvp_id)
    await message.answer(f"Введи <b>ID</b> игрока для дуэли.\nТвой ID: <code>{uid}</code>", parse_mode="HTML")


@router.message(Game.pvp_id)
async def pvp_invite(message: Message, state: FSMContext, bot: Bot):
    uid = message.from_user.id
    target = parse_amount(message.text)
    if not target:
        return await message.answer("Нужен числовой ID.")
    await state.set_state(None)
    if target == uid:
        return await message.answer("Нельзя с собой.")
    me, enemy = await game["get_user"](uid), await game["get_user"](target)
    if not enemy:
        return await message.answer("Игрок не найден.")
    if await matches.find("pvp", uid):
        return await message.answer("Сначала закончи прошлую дуэль.")
    match = await matches.create("pvp", uid, target, 0, {"status": "pending"})
    try:
        await bot.send_message(
            target,
            f"⚔️ {escape(me['name'])} ({me['level']} ур.) вызывает тебя на дуэль!",
            reply_markup=kb([("✅ Принять", f"pv:{match['id']}:accept")], [("❌ Отклонить", f"pv:{match['id']}:decline")]),
            parse_mode="HTML",
        )
    except TelegramAPIError:
        await matches.finish(match["id"])
        return await message.answer("Не удалось отправить вызов (игрок заблокировал бота?)")
    await message.answer("Вызов отправлен!", reply_markup=kb([("❌ Отменить вызов", f"pv:{match['id']}:cancel")]))


@router.callback_query(F.data.startswith("pv:"))
async def pvp_action(callback: CallbackQuery, bot: Bot):
    _, raw_id, action = callback.data.split(":")
    uid = callback.from_user.id
    async with matches.locks[int(raw_id)]:
        match = await matches.load(int(raw_id))
        if not match or match["kind"] != "pvp" or uid not in (match["p1"], match["p2"]):
            return await callback.answer("Дуэль уже закончена", show_alert=True)
        state = match["state"]

        if state["status"] == "pending":
            if action == "cancel" and uid == match["p1"]:
                await matches.finish(match["id"])
                await callback.message.edit_text("Вызов отменён.")
            elif action == "decline" and uid == match["p2"]:
                await matches.finish(match["id"])
                await callback.message.edit_text("Вызов отклонён.")
                try:
                    await bot.send_message(match["p1"], "❌ Твой вызов на дуэль отклонили.")
                except TelegramAPIError:
                    pass
            elif action == "accept" and uid == match["p2"]:
                if await matches.find("pvp", uid):
                    return await callback.answer("Сначала закончи свою дуэль или отмени вызов", show_alert=True)
                first = random.choice([match["p1"], match["p2"]])
                state.update(status="active", turn=first, turns=0, log=[], f={
                    str(u): fighter(await game["get_user"](u)) for u in (match["p1"], match["p2"])
                })
                state["log"].append(f"Первым ходит {state['f'][str(first)]['name']}")
                await board.show(bot, match, lambda u: render(match, u), callback)
                await matches.save(match)
            return await callback.answer()

        foe = other(match, uid)
        me = state["f"][str(uid)]
        if action == "giveup":
            state["log"].append(f"{me['name']} сдаётся")
            await end_duel(bot, match, foe, "Бой окончен сдачей.", callback)
            return await callback.answer()
        if action == "idle":
            if state["turn"] == uid:
                return await callback.answer("Сейчас твой ход")
            left = int(IDLE_LIMIT - (time.time() - match["updated"]))
            if left > 0:
                return await callback.answer(f"Подожди ещё {left} сек.", show_alert=True)
            await end_duel(bot, match, uid, "Соперник не сделал ход за 5 минут.", callback)
            return await callback.answer()
        if state["turn"] != uid:
            return await callback.answer("Сейчас не твой ход")

        if action in ("hit", "strong"):
            state["log"].append(strike(state, uid, foe, action == "strong"))
        elif action == "block":
            me["block"] = True
            state["log"].append(f"{me['name']} встаёт в защиту")
        elif action == "heal":
            if me["heals"] >= MAX_HEALS:
                return await callback.answer("Лимит стимпаков на дуэль", show_alert=True)
            if me["hp"] >= me["max_hp"]:
                return await callback.answer("HP и так полное")
            async with aiosqlite.connect(DB_NAME) as db:
                cur = await db.execute(
                    "UPDATE inventory SET quantity=quantity-1 WHERE user_id=? AND item_id='stimpack' AND quantity>0",
                    (uid,),
                )
                await db.commit()
            if cur.rowcount != 1:
                return await callback.answer("Нет стимпаков!", show_alert=True)
            me["heals"] += 1
            me["hp"] = min(me["max_hp"], me["hp"] + HEAL_HP)
            state["log"].append(f"{me['name']} лечится: +{HEAL_HP} HP")
        else:
            return await callback.answer()

        state["turns"] += 1
        state["turn"] = foe
        if state["f"][str(foe)]["hp"] <= 0:
            await end_duel(bot, match, uid, "Соперник повержен.", callback)
        elif state["turns"] >= MAX_TURNS:
            share = lambda u: state["f"][str(u)]["hp"] / state["f"][str(u)]["max_hp"]
            await end_duel(bot, match, max((uid, foe), key=share),
                           "Время вышло: победил тот, у кого осталось больше HP.", callback)
        else:
            await board.show(bot, match, lambda u: render(match, u), callback)
            await matches.save(match)
        await callback.answer()
