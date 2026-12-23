"""Показ общей партии всем игрокам."""
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import BufferedInputFile, CallbackQuery, InputMediaPhoto

import matches


def _media(text: str, image: bytes) -> InputMediaPhoto:
    return InputMediaPhoto(media=BufferedInputFile(image, "table.png"), caption=text, parse_mode="HTML")


async def show(bot: Bot, match: dict, render, actor: CallbackQuery | None = None, quiet=()):
    """render(user_id) -> (text, keyboard) или (text, keyboard, картинка).

    Тому, кто нажал, и игрокам из quiet сообщение обновляется на месте. Остальным приходит
    новое, чтобы они получили уведомление о ходе.
    """
    state = match["state"]
    messages = state.setdefault("msg", {})
    # У кого сейчас сообщение с картинкой: текст и фото друг в друга не редактируются
    photos = set(state.get("photos", []))
    for user_id in state.get("players") or (match["p1"], match["p2"]):
        # Отрицательные номера — боты
        if not user_id or user_id < 0:
            continue
        text, markup, *rest = render(user_id)
        image = rest[0] if rest else None
        acting = actor is not None and actor.from_user.id == user_id
        old = actor.message.message_id if acting else messages.get(str(user_id))
        try:
            if old and (acting or user_id in quiet):
                had_photo = bool(getattr(actor.message, "photo", None)) if acting else user_id in photos
                if had_photo == bool(image):
                    try:
                        if image:
                            await bot.edit_message_media(_media(text, image), chat_id=user_id,
                                                         message_id=old, reply_markup=markup)
                        else:
                            await bot.edit_message_text(text, chat_id=user_id, message_id=old,
                                                        reply_markup=markup, parse_mode="HTML")
                        messages[str(user_id)] = old
                        continue
                    except TelegramBadRequest as error:
                        if "not modified" in str(error):
                            continue
            if old:
                try:
                    await bot.delete_message(user_id, old)
                except TelegramAPIError:
                    pass
            if image:
                sent = await bot.send_photo(user_id, BufferedInputFile(image, "table.png"), caption=text,
                                            reply_markup=markup, parse_mode="HTML")
                photos.add(user_id)
            else:
                sent = await bot.send_message(user_id, text, reply_markup=markup, parse_mode="HTML")
                photos.discard(user_id)
            messages[str(user_id)] = sent.message_id
        except TelegramAPIError:
            pass
    state["photos"] = list(photos)


async def resend(message, user_id: int, match: dict, view):
    """Показывает партию заново по кнопке меню, не сбивая таймер хода."""
    text, markup, *rest = view
    photos = set(match["state"].get("photos", []))
    if rest:
        sent = await message.answer_photo(BufferedInputFile(rest[0], "table.png"), caption=text,
                                          reply_markup=markup, parse_mode="HTML")
        photos.add(user_id)
    else:
        sent = await message.answer(text, reply_markup=markup, parse_mode="HTML")
        photos.discard(user_id)
    match["state"]["photos"] = list(photos)
    match["state"].setdefault("msg", {})[str(user_id)] = sent.message_id
    await matches.save(match, touch=False)


async def card(callback: CallbackQuery, text: str, markup, image: bytes | None = None, new: bool = False):
    """Обновляет меню на месте; если меняется вид (текст ↔ картинка) или new — шлёт новое сообщение."""
    message = callback.message
    had_photo = bool(getattr(message, "photo", None))
    if not new and had_photo == bool(image):
        try:
            if image:
                await message.edit_media(_media(text, image), reply_markup=markup)
            else:
                await message.edit_text(text, reply_markup=markup, parse_mode="HTML")
            return
        except TelegramBadRequest as error:
            if "not modified" in str(error):
                return
    if image:
        await message.answer_photo(BufferedInputFile(image, "card.png"), caption=text,
                                   reply_markup=markup, parse_mode="HTML")
    else:
        await message.answer(text, reply_markup=markup, parse_mode="HTML")
