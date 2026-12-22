"""Показ общей партии всем игрокам."""
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import CallbackQuery

import matches


async def show(bot: Bot, match: dict, render, actor: CallbackQuery | None = None, quiet=()):
    """render(user_id) -> (text, keyboard).

    Тому, кто нажал, и игрокам из quiet сообщение обновляется на месте. Остальным приходит
    новое, чтобы они получили уведомление о ходе.
    """
    messages = match["state"].setdefault("msg", {})
    for user_id in match["state"].get("players") or (match["p1"], match["p2"]):
        if not user_id:
            continue
        text, markup = render(user_id)
        try:
            if actor and actor.from_user.id == user_id:
                await actor.message.edit_text(text, reply_markup=markup, parse_mode="HTML")
                messages[str(user_id)] = actor.message.message_id
                continue
            old = messages.get(str(user_id))
            if old and user_id in quiet:
                try:
                    await bot.edit_message_text(text, chat_id=user_id, message_id=old,
                                                reply_markup=markup, parse_mode="HTML")
                    continue
                except TelegramBadRequest as error:
                    if "not modified" in str(error):
                        continue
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
