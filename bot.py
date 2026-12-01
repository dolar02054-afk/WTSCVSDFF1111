# Telegram helper bot (aiogram 3 + Business Connection)
import asyncio
import logging
import re
import os
from datetime import datetime
import zoneinfo

from aiohttp import web
from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    Message,
    CallbackQuery,
    BufferedInputFile,
    BusinessConnection,
)
from aiogram.exceptions import TelegramRetryAfter, TelegramBadRequest

from config import BOT_TOKEN
from database import (
    init_db,
    ensure_user,
    update_settings,
    set_ghost_chat,
    set_business_connection,
    is_muted,
    add_mute,
    remove_mute,
    get_muted_list,
    save_mute_notice,
    get_all_users,
)
from keyboards import main_menu_kb, settings_kb, ghost_kb, cancel_kb, mutes_kb, mute_notice_kb
from animations import animate_acu, animate_ace, animate_aha

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

bot = Bot(token=BOT_TOKEN)
storage = MemoryStorage()
dp = Dispatcher(storage=storage)
router = Router()

MAX_SPAM = 20
KYIV_TZ = zoneinfo.ZoneInfo("Europe/Kyiv")

_owner_cache: dict[str, int] = {}
_original_names: dict[int, str] = {}

class GhostStates(StatesGroup):
    waiting_chat = State()
    active = State()


def get_time_str() -> str:
    now = datetime.now(KYIV_TZ)
    return now.strftime("[%H:%M]")


async def get_owner_id(connection_id: str) -> int | None:
    if connection_id in _owner_cache:
        return _owner_cache[connection_id]
    try:
        conn = await bot.get_business_connection(connection_id)
    except Exception as e:
        logger.error(f"Cannot get business connection: {e}")
        return None
    _owner_cache[connection_id] = conn.user.id
    return conn.user.id


async def notify(owner_id: int, text: str):
    try:
        await bot.send_message(owner_id, text)
    except Exception as e:
        logger.warning(f"Cannot notify {owner_id}: {e}")


async def send_text(chat_id: int, text: str, bc_id: str | None = None):
    for attempt in range(3):
        try:
            return await bot.send_message(
                chat_id=chat_id,
                text=text,
                business_connection_id=bc_id,
            )
        except TelegramRetryAfter as e:
            if attempt == 2:
                raise
            await asyncio.sleep(e.retry_after + 0.5)


async def delete_business_msg(bc_id: str, message_id: int):
    try:
        await bot.delete_business_messages(
            business_connection_id=bc_id,
            message_ids=[message_id],
        )
    except Exception as e:
        logger.warning(f"Cannot delete business message: {e}")


def parse_spam(text: str) -> tuple[str, int] | None:
    match = re.match(r"\.spam\s+(.+?)\s*\((\d+)\)\s*$", text, re.DOTALL | re.IGNORECASE)
    if match:
        content, count = match.group(1).strip(), int(match.group(2))
    else:
        parts = text[6:].rsplit(maxsplit=1)
        if len(parts) == 2 and parts[1].isdigit():
            content, count = parts[0].strip(), int(parts[1])
        else:
            return None
    if not content:
        return None
    return content, max(1, min(count, MAX_SPAM))


async def run_command(
    text: str,
    *,
    owner_id: int,
    chat_id: int,
    bc_id: str | None,
    msg_id: int | None = None,
    mute_target: int | None = None,
) -> bool:
    low = text.lower()

    if low.startswith(".acu "):
        content = text[5:].strip()
        if content:
            await animate_acu(bot, chat_id, content, bc_id, message_id=msg_id)
        return True

    if low.startswith(".ace "):
        content = text[5:].strip()
        if content:
            await animate_ace(bot, chat_id, content, bc_id, message_id=msg_id)
        return True

    if low in (".аха", ".aha"):
        await animate_aha(bot, chat_id, bc_id, message_id=msg_id)
        return True

    if low == ".mute" or low.startswith(".mute "):
        if mute_target is None:
            await notify(owner_id, "Напиши .mute прямо в чате с человеком.")
        elif await is_muted(owner_id, mute_target):
            await remove_mute(owner_id, mute_target)
            await notify(owner_id, f"🔊 Мьют снят с id {mute_target}.")
        else:
            await add_mute(owner_id, mute_target)
            if msg_id and bc_id:
                await delete_business_msg(bc_id, msg_id)
            try:
                notice_msg = await bot.send_message(
                    chat_id=chat_id,
                    text="🔇 Мьют включён, ти лох#",
                    business_connection_id=bc_id,
                    reply_markup=mute_notice_kb(owner_id, mute_target)
                )
                await save_mute_notice(owner_id, mute_target, chat_id, notice_msg.message_id)
            except Exception as e:
                logger.warning(f"Cannot send mute notice: {e}")
        return True

    if low == ".unmute" or low.startswith(".unmute "):
        if mute_target is not None:
            await remove_mute(owner_id, mute_target)
            await notify(owner_id, f"🔊 Мьют снят с id {mute_target}.")
        if msg_id and bc_id:
            await delete_business_msg(bc_id, msg_id)
        return True

    if low.startswith(".spam "):
        parsed = parse_spam(text)
        if not parsed:
            await notify(owner_id, "Формат: .spam текст (количество)")
            if msg_id and bc_id:
                await delete_business_msg(bc_id, msg_id)
            return True

        content, count = parsed
        if msg_id and bc_id:
            await delete_business_msg(bc_id, msg_id)

        sent = 0
        for _ in range(count):
            try:
                await send_text(chat_id, content, bc_id)
                sent += 1
            except Exception as e:
                await notify(owner_id, f"Ошибка спама: {e}")
                break
            await asyncio.sleep(0.05) # ЗМЕНШЕНО ЗАТРИМКУ
        else:
            if bc_id:
                await notify(owner_id, f"✅ Отправлено {sent} сообщений")
        return True

    return False


_FILENAMES = {
    "photo": "photo.jpg", "video": "video.mp4", "animation": "animation.mp4",
    "audio": "audio.mp3", "voice": "voice.ogg", "document": "file",
    "video_note": "video_note.mp4", "sticker": "sticker.webp",
}

def _get_media(message: Message):
    if message.photo:
        return "photo", message.photo[-1].file_id
    for kind in ("video", "animation", "audio", "voice", "document", "video_note", "sticker"):
        obj = getattr(message, kind, None)
        if obj:
            return kind, obj.file_id
    return None, None

async def send_content(message: Message, owner_id: int):
    if message.text:
        await bot.send_message(owner_id, message.text, entities=message.entities, parse_mode=None)
        return
    kind, file_id = _get_media(message)
    if not kind:
        await bot.send_message(owner_id, f"[тип сообщения не поддерживается: {message.content_type}]")
        return
    kwargs = {}
    if kind not in ("video_note", "sticker") and message.caption:
        kwargs["caption"] = message.caption
        kwargs["caption_entities"] = message.caption_entities
        kwargs["parse_mode"] = None
    send = getattr(bot, f"send_{kind}")
    try:
        await send(chat_id=owner_id, **{kind: file_id}, **kwargs)
    except Exception as e:
        logger.info(f"Send by file_id failed ({e}), trying re-upload")
        buf = await bot.download(file_id)
        if buf is None:
            raise
        name = _FILENAMES[kind]
        if kind == "document" and message.document and message.document.file_name:
            name = message.document.file_name
        data = BufferedInputFile(buf.read(), filename=name)
        await send(chat_id=owner_id, **{kind: data}, **kwargs)


async def relay_to_owner(message: Message, owner_id: int, ghost: bool = False):
    sender = message.from_user
    name = sender.full_name if sender else (message.chat.full_name or "unknown")
    header = ("👻 " if ghost else "📥 ") + f"Сообщение от {name}"
    if sender and sender.username:
        header += f" (@{sender.username})"
    header += f"\nid: {sender.id if sender else message.chat.id}"
    try:
        await bot.send_message(owner_id, header)
        await send_content(message, owner_id)
    except Exception as e:
        logger.warning(f"Cannot save message: {e}")


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    await ensure_user(message.from_user.id)
    text = (
        "привет)\nэто бот-помощник,\nу которого есть такие функции:\n\n"
        "1 — сохранение сообщений 🙈\n2 — классные анимации 💋\n"
        "3 — МЮТ И СПАМ 🤯\n4 — режим привида 👻\n\n"
        "САМОЕ ГЛАВНОЕ — ВСЁ МОЖНО НАСТРОИТЬ!!!\n\n"
        "Сначала подключи бота через «Автоматизация чатов» в настройках Telegram."
    )
    await message.answer(text, reply_markup=main_menu_kb())


@router.callback_query(F.data == "back_main")
async def back_main(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    try:
        await callback.message.edit_text(
            "Главное меню. Выбери действие:",
            reply_markup=main_menu_kb(),
        )
    except TelegramBadRequest as e:
        if "message is not modified" in str(e):
            pass
        else:
            raise e
    await callback.answer()


@router.callback_query(F.data == "help")
async def help_menu(callback: CallbackQuery):
    text = (
        "❓ Помощь\n\n"
        "✨ Анимации\n.acu текст — по буквам\n.ace текст — крутящийся\n.аха — смех\n\n"
        "🔇 Мьют\n.mute — включить (удаляет его сообщения)\n.mute ещё раз или .unmute — выключить\n\n"
        "📢 Спам\n.spam текст (5)\n\n"
        "👻 Привид\nПишешь боту — уходит в выбранный чат, ответы приходят сюда. Выход: /ghost_exit"
    )
    try:
        await callback.message.edit_text(text, reply_markup=main_menu_kb())
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.callback_query(F.data == "how_to_connect")
async def how_to_connect(callback: CallbackQuery):
    text = (
        "📖 Как подключить бота\n\n"
        "1. Создай бота у @BotFather и включи Business Mode.\n"
        "2. Настройки → Автоматизация чатов.\n"
        "3. Добавь бота и выдай права: Читать, Отвечать, Удалять, Змінювати ім'я.\n"
        "4. Выбери чаты для работы."
    )
    try:
        await callback.message.edit_text(text, reply_markup=main_menu_kb())
    except TelegramBadRequest:
        pass
    await callback.answer()


async def _show_mutes(callback: CallbackQuery):
    muted = await get_muted_list(callback.from_user.id)
    text = "🔇 Мьюты\n\nНажми на кнопку, чтобы снять мьют." if muted else "🔇 Мьюты\n\nСписок пуст. Напиши .mute в диалоге."
    try:
        await callback.message.edit_text(text, reply_markup=mutes_kb(muted))
    except TelegramBadRequest:
        pass


@router.callback_query(F.data == "mutes")
async def mutes_menu(callback: CallbackQuery):
    await _show_mutes(callback)
    await callback.answer()


@router.callback_query(F.data.startswith("unmute_"))
async def unmute_btn(callback: CallbackQuery):
    target = int(callback.data.removeprefix("unmute_"))
    await remove_mute(callback.from_user.id, target)
    await _show_mutes(callback)
    await callback.answer("Мьют снят")


@router.callback_query(F.data.startswith("notice_unmute:"))
async def notice_unmute_btn(callback: CallbackQuery):
    try:
        _, owner_s, target_s = callback.data.split(":")
        owner_id, target_id = int(owner_s), int(target_s)
    except ValueError:
        await callback.answer("Ошибка")
        return

    await remove_mute(owner_id, target_id)
    
    if callback.from_user.id == target_id:
        await callback.answer("куда так швидко 😏", show_alert=True)
    else:
        await callback.answer("Мьют отключён ✅")

    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass


@router.callback_query(F.data == "settings")
async def open_settings(callback: CallbackQuery):
    user = await ensure_user(callback.from_user.id)
    text = (
        "опа настройка\n"
        "здесь можно настроить помощника:\n\n"
        "• Время в имени — бот будет каждую минуту менять твоё имя в Telegram, добавляя [ГГ:ХХ] по Киеву.\n"
        "• Сохранение сообщений — пересылка входящих в этот чат."
    )
    try:
        await callback.message.edit_text(text, reply_markup=settings_kb(user["settings"]))
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.callback_query(F.data.startswith("toggle_"))
async def toggle_setting(callback: CallbackQuery):
    key = callback.data.replace("toggle_", "")
    user = await ensure_user(callback.from_user.id)
    settings = user["settings"]
    settings[key] = not settings.get(key, False)
    await update_settings(callback.from_user.id, settings)
    
    if key == "time_after_nick" and not settings[key]:
        bc_id = user.get("business_connection_id")
        if bc_id and callback.from_user.id in _original_names:
            original = _original_names[callback.from_user.id]
            try:
                await bot.set_business_account_name(business_connection_id=bc_id, first_name=original)
            except Exception:
                pass

    try:
        await callback.message.edit_reply_markup(reply_markup=settings_kb(settings))
    except TelegramBadRequest:
        pass
    await callback.answer(f"{'Включено' if settings[key] else 'Выключено'}")


@router.callback_query(F.data == "ghost_mode")
async def ghost_menu(callback: CallbackQuery, state: FSMContext):
    user = await ensure_user(callback.from_user.id)
    ghost_chat_id = user.get("ghost_chat_id")
    has_chat = bool(ghost_chat_id)
    status = f"активен (чат {ghost_chat_id})" if has_chat else "не выбран"
    text = (
        f"👻 Режим привида\n\nСтатус: {status}\n\n"
        "Всё, что ты пишешь боту, уходит в выбранный чат от твоего имени. Ответы приходят сюда."
    )
    try:
        await callback.message.edit_text(text, reply_markup=ghost_kb(has_chat))
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.callback_query(F.data == "ghost_select_chat")
async def ghost_select(callback: CallbackQuery, state: FSMContext):
    await state.set_state(GhostStates.waiting_chat)
    await callback.message.answer("Перешли сообщение из нужного чата или напиши id.\nДля отмены нажми кнопку.", reply_markup=cancel_kb())
    await callback.answer()


@router.callback_query(F.data == "ghost_exit")
async def ghost_exit(callback: CallbackQuery, state: FSMContext):
    await set_ghost_chat(callback.from_user.id, None)
    await state.clear()
    try:
        await callback.message.edit_text("Режим привида выключен.", reply_markup=main_menu_kb())
    except TelegramBadRequest:
        pass
    await callback.answer()


def extract_forward_chat_id(message: Message) -> int | None:
    origin = getattr(message, "forward_origin", None)
    if origin is not None:
        t = getattr(origin, "type", None)
        if t == "user": return origin.sender_user.id
        if t == "chat": return origin.sender_chat.id
        if t == "channel": return origin.chat.id
        return None
    chat = getattr(message, "forward_from_chat", None)
    if chat: return chat.id
    user = getattr(message, "forward_from", None)
    if user: return user.id
    return None


@router.message(GhostStates.waiting_chat)
async def ghost_set_chat(message: Message, state: FSMContext):
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("Отменено.", reply_markup=main_menu_kb())
        return

    chat_id = extract_forward_chat_id(message)
    if chat_id is None and message.text:
        text = message.text.strip()
        if text.startswith("@"):
            try:
                chat = await bot.get_chat(text)
                chat_id = chat.id
            except Exception:
                await message.answer("Не смог найти такой чат.")
                return
        elif text.lstrip("-").isdigit():
            chat_id = int(text)

    if not chat_id:
        await message.answer("Не понял чат. Перешли сообщение или напиши id.")
        return

    await set_ghost_chat(message.from_user.id, chat_id)
    await state.set_state(GhostStates.active)
    await message.answer(
        f"Чат установлен (id: {chat_id}).\nТеперь всё, что пишешь боту — уйдёт туда.\nВыход — /ghost_exit.",
        reply_markup=main_menu_kb(),
    )


@router.message(Command("ghost_exit"))
async def cmd_ghost_exit(message: Message, state: FSMContext):
    await set_ghost_chat(message.from_user.id, None)
    await state.clear()
    await message.answer("Режим привида выключен.")


@router.business_connection()
async def on_business_connection(business_connection: BusinessConnection):
    user_id = business_connection.user.id
    await ensure_user(user_id)
    if business_connection.is_enabled:
        _owner_cache[business_connection.id] = user_id
        await set_business_connection(user_id, business_connection.id)
        if business_connection.user.first_name:
            _original_names[user_id] = business_connection.user.first_name
        try:
            await bot.send_message(user_id, "✅ Бот успешно подключён к твоему аккаунту.")
        except Exception:
            pass
    else:
        _owner_cache.pop(business_connection.id, None)
        await set_business_connection(user_id, None)


@router.business_message()
async def on_business_message(message: Message):
    bc_id = message.business_connection_id
    if not bc_id:
        return
    if getattr(message, "sender_business_bot", None):
        return

    owner_id = await get_owner_id(bc_id)
    if owner_id is None:
        return

    user = await ensure_user(owner_id)
    settings = user["settings"]
    if user.get("business_connection_id") != bc_id:
        await set_business_connection(owner_id, bc_id)

    chat_id = message.chat.id
    sender_id = message.from_user.id if message.from_user else None

    if sender_id == owner_id:
        if message.text and message.text.startswith("."):
            await run_command(
                message.text.strip(),
                owner_id=owner_id,
                chat_id=chat_id,
                bc_id=bc_id,
                msg_id=message.message_id,
                mute_target=chat_id,
            )
        return

    if await is_muted(owner_id, chat_id):
        await delete_business_msg(bc_id, message.message_id)
        try:
            await bot.send_message(
                chat_id=chat_id,
                text="куда так швидко 😏 (ти в мьюті)",
                business_connection_id=bc_id,
            )
        except Exception:
            pass
        return

    is_ghost = user.get("ghost_chat_id") == chat_id
    if settings.get("save_messages") or is_ghost:
        await relay_to_owner(message, owner_id, ghost=is_ghost)


@router.message(F.text)
async def text_handler(message: Message, state: FSMContext):
    owner_id = message.from_user.id
    user = await ensure_user(owner_id)
    text = message.text.strip()
    settings = user["settings"]
    business_connection_id = user.get("business_connection_id")
    ghost_chat_id = user.get("ghost_chat_id")

    if ghost_chat_id and not text.startswith((".", "/")):
        if not business_connection_id:
            await message.answer("Бот не подключён через «Автоматизация чатов».")
            return
        try:
            await send_text(ghost_chat_id, text, business_connection_id)
            await message.answer("→ отправлено")
        except Exception as e:
            await message.answer(f"Не смог отправить: {e}")
        return

    if text.startswith("."):
        target_chat = ghost_chat_id or message.chat.id
        bc_id = business_connection_id if ghost_chat_id else None
        handled = await run_command(
            text, owner_id=owner_id, chat_id=target_chat, bc_id=bc_id, msg_id=None, mute_target=ghost_chat_id,
        )
        if handled:
            return


# ==========================================
# ФОНОВА ЗАДАЧА ДЛЯ ОНОВЛЕННЯ ЧАСУ В ІМЕНІ
# ==========================================
async def name_updater_task():
    while True:
        try:
            users = await get_all_users()
            for user in users:
                if not user["settings"].get("time_after_nick"):
                    continue
                
                bc_id = user.get("business_connection_id")
                if not bc_id:
                    continue
                
                if user["user_id"] not in _original_names:
                    try:
                        conn = await bot.get_business_connection(bc_id)
                        _original_names[user["user_id"]] = conn.user.first_name
                    except Exception:
                        continue
                
                original_name = _original_names[user["user_id"]]
                time_str = get_time_str()
                new_name = f"{original_name} {time_str}"[:64]
                
                try:
                    await bot.set_business_account_name(
                        business_connection_id=bc_id,
                        first_name=new_name
                    )
                except Exception as e:
                    logger.debug(f"Не вдалося оновити ім'я для {user['user_id']}: {e}")
                    
        except Exception as e:
            logger.error(f"Помилка в tasks: {e}")
            
        await asyncio.sleep(60)


# ==========================================
# ВЕБ-СЕРВЕР ДЛЯ RENDER (ЩОБ НЕ ВБИВАЛО)
# ==========================================
async def handle_web(request):
    return web.Response(text="Bot is running!")

async def start_web_server():
    app = web.Application()
    app.router.add_get("/", handle_web)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", 8080))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()

async def main():
    await init_db()
    dp.include_router(router)
    
    # Запускаємо веб-сервер (для Render)
    asyncio.create_task(start_web_server())
    
    # Запускаємо оновлення імені
    asyncio.create_task(name_updater_task())
    
    logger.info("Bot starting...")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())