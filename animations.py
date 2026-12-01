# Telegram helper bot — text animations
import asyncio
import logging
import math

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter

logger = logging.getLogger(__name__)


async def _send(bot: Bot, chat_id: int, text: str, business_connection_id: str | None):
    for attempt in range(3):
        try:
            return await bot.send_message(
                chat_id=chat_id,
                text=text,
                business_connection_id=business_connection_id,
            )
        except TelegramRetryAfter as e:
            if attempt == 2:
                raise
            await asyncio.sleep(e.retry_after + 0.5)


async def _edit(
    bot: Bot,
    chat_id: int,
    message_id: int,
    text: str,
    business_connection_id: str | None,
) -> bool:
    for _ in range(3):
        try:
            await bot.edit_message_text(
                text=text,
                chat_id=chat_id,
                message_id=message_id,
                business_connection_id=business_connection_id,
            )
            return True
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after + 0.5)
        except TelegramBadRequest as e:
            if "not modified" not in str(e).lower():
                logger.warning(f"edit_message_text failed: {e}")
            return False
    return False


async def _show(
    bot: Bot,
    chat_id: int,
    message_id: int | None,
    text: str,
    business_connection_id: str | None,
) -> int:
    if message_id is None:
        msg = await _send(bot, chat_id, text, business_connection_id)
        return msg.message_id
    await _edit(bot, chat_id, message_id, text, business_connection_id)
    return message_id


async def animate_acu(
    bot: Bot,
    chat_id: int,
    text: str,
    business_connection_id: str | None = None,
    message_id: int | None = None,
    delay: float = 0.6,
    max_frames: int = 20,
) -> int | None:
    text = text.strip()
    if not text:
        return message_id

    n = len(text)
    step = max(1, math.ceil(n / max_frames))
    lengths = list(range(step, n, step)) + [n]

    msg_id = message_id
    shown = False
    for ln in lengths:
        frame = text[:ln]
        if not frame.strip():
            continue
        if not shown:
            msg_id = await _show(bot, chat_id, msg_id, frame, business_connection_id)
            shown = True
        else:
            await _edit(bot, chat_id, msg_id, frame, business_connection_id)
        if ln != n:
            await asyncio.sleep(delay)
    return msg_id


async def animate_ace(
    bot: Bot,
    chat_id: int,
    text: str,
    business_connection_id: str | None = None,
    message_id: int | None = None,
    delay: float = 0.7,
    frames: int = 14,
) -> int | None:
    text = text.strip()
    if not text:
        return message_id

    msg_id = await _show(bot, chat_id, message_id, text, business_connection_id)
    n = len(text)
    if n == 1:
        return msg_id

    step = max(1, n // 6) % n or 1
    cur = text
    for _ in range(frames):
        await asyncio.sleep(delay)
        cur = cur[-step:] + cur[:-step]
        await _edit(bot, chat_id, msg_id, cur, business_connection_id)

    await asyncio.sleep(delay)
    await _edit(bot, chat_id, msg_id, text, business_connection_id)
    return msg_id


async def animate_aha(
    bot: Bot,
    chat_id: int,
    business_connection_id: str | None = None,
    message_id: int | None = None,
) -> int | None:
    laughs = [
        "хахахаХАХХАХХАХАХАХхаххах",
        "ААХАААХАХАХХАХХААХХАХАХАХХАХ\nахХАХХАХАХХАХХАахХАХХХАхАХ",
        "ХАХАХАХАХА",
    ]
    msg_id = await _show(bot, chat_id, message_id, laughs[0], business_connection_id)
    for laugh in laughs[1:]:
        await asyncio.sleep(0.5)
        await _send(bot, chat_id, laugh, business_connection_id)
    return msg_id