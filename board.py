"""Показ общей партии обоим игрокам."""
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery

import matches


async def show(bot: Bot, match: dict, render, actor: CallbackQuery | None = None):
    """render(user_id) -> (text, keyboard).

    Тому, кто нажал, сообщение обновляется на месте. Сопернику приходит новое,
    чтобы он получил уведомление о ходе.
    """
    messages = match["state"].setdefault("msg", {})
    for user_id in (match["p1"], match["p2"]):
        if not user_id:
            continue
        text, markup = render(user_id)
        try:
            if actor and actor.from_user.id == user_id:
                await actor.message.edit_text(text, reply_markup=markup, parse_mode="HTML")
                messages[str(user_id)] = actor.message.message_id
                continue
            old = messages.get(str(user_id))
            if old:
                try:
                    await bot.delete_message(user_id, old)
                except TelegramAPIError:
                    pass
            sent = await bot.send_message(user_id, text, reply_markup=markup, parse_mode="HTML")
            messages[str(user_id)] = sent.message_id
        except TelegramAPIError:
            pass


async def resend(message, user_id: int, match: dict, view):
    """Показывает партию заново по кнопке меню, не сбивая таймер хода."""
    text, markup = view
    sent = await message.answer(text, reply_markup=markup, parse_mode="HTML")
    match["state"].setdefault("msg", {})[str(user_id)] = sent.message_id
    await matches.save(match, touch=False)
