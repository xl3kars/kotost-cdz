from __future__ import annotations

import asyncio
import logging
import sys
from logging.handlers import RotatingFileHandler

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramConflictError
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, BotCommandScopeChat, ErrorEvent

from . import ai, backup as backup_mod
from .changelog import ReleaseNotice, changelog
from .config import settings
from .db import Database
from .handlers import admin, payments, user
from .health import start_health_server
from .middlewares import AccessMiddleware, AlbumMiddleware
from .net import system_proxy

USER_COMMANDS = [
    BotCommand(command="start", description="🐾 Главное меню"),
    BotCommand(command="settings", description="⚙️ Настройки ответов"),
    BotCommand(command="cdz", description="📚 Найти ЦДЗ"),
    BotCommand(command="changelog", description="✨ Что нового в боте"),
    BotCommand(command="help", description="💡 Как отправить задание"),
    BotCommand(command="profile", description="👤 Профиль и запросы"),
    BotCommand(command="sub", description="🆓 Free и 💎 Mega"),
    BotCommand(command="balance", description="💰 Баланс и пополнение"),
    BotCommand(command="buy", description="⭐ Пополнить за звёзды"),
    BotCommand(command="terms", description="📋 Условия оплаты"),
    BotCommand(command="paysupport", description="🧾 Помощь с оплатой"),
]

ADMIN_COMMANDS = USER_COMMANDS + [
    BotCommand(command="admin", description="Админ-панель"),
    BotCommand(command="stats", description="Статистика"),
    BotCommand(command="grant", description="Выдать Mega"),
    BotCommand(command="unmega", description="Снять Mega"),
    BotCommand(command="block", description="Заблокировать"),
    BotCommand(command="unblock", description="Разблокировать"),
    BotCommand(command="del", description="Удалить аккаунт"),
    BotCommand(command="id", description="Мой Telegram ID"),
]


async def setup_bot_profile(bot: Bot) -> None:
    try:
        await bot.set_my_description(
            description=(
                "🐾 КотостьЦДЗ  ·  Помощник с домашкой\n\n"
                "📸 Пришли фото задания, скрин ЦДЗ, PDF или DOCX. Можно просто написать условие.\n"
                "✏️ Покажу решение по шагам и объясню сложные места.\n"
                "📐 Для геометрии подготовлю чертёж.\n\n"
                "🎁 Free · 20 запросов в день. Дополнительно — 1 ₽ за ответ по желанию. "
                "Пополнение за Telegram Stars ⭐"
            )
        )
        await bot.set_my_short_description(
            short_description="🐾 Домашка по шагам · Фото, ЦДЗ, PDF и DOCX. 🆓 Free · 20 запросов в день."
        )
        await bot.set_my_commands(USER_COMMANDS)
        for admin_id in settings.admin_ids:
            try:
                await bot.set_my_commands(
                    ADMIN_COMMANDS, scope=BotCommandScopeChat(chat_id=admin_id)
                )
            except Exception:
                pass
    except Exception:
        logging.getLogger("kotostcdz").warning("failed to update bot profile", exc_info=True)


def setup_logging() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    settings.log_path.parent.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
    )
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(formatter)
    root.addHandler(stream)
    file_handler = RotatingFileHandler(
        settings.log_path, maxBytes=5_000_000, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)


async def main() -> None:
    setup_logging()
    log = logging.getLogger("kotostcdz")
    log.info("starting KotostCDZ (provider=%s, model=%s)", settings.ai_provider, settings.ai_model)

    db = Database(settings.db_path)
    if await backup_mod.restore(db.path):
        log.info("database restored from HF dataset %s", settings.hf_db_repo)
    await db.connect()

    proxy = system_proxy()
    session = AiohttpSession(proxy=proxy) if proxy else None
    if proxy:
        log.info("using system proxy for Telegram")
    bot = Bot(
        settings.bot_token,
        session=session,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())
    dp.message.middleware(AlbumMiddleware())
    dp.message.middleware(AccessMiddleware(db))
    notices = ReleaseNotice()
    dp.message.middleware(notices)
    dp.callback_query.middleware(AccessMiddleware(db))
    dp.include_routers(payments.router, admin.router, user.router)

    @dp.errors()
    async def on_error(event: ErrorEvent) -> bool:
        log.error("update error: %r", event.exception, exc_info=event.exception)
        return True

    runner = None
    try:
        runner = await start_health_server(settings.port)
    except OSError as exc:
        log.warning("health server not started on port %s: %s", settings.port, exc)

    stop_event = asyncio.Event()
    backup_task = asyncio.create_task(backup_mod.backup_loop(db, stop_event))

    try:
        me = await bot.get_me()
        log.info("bot @%s started", me.username)
        await setup_bot_profile(bot)
        for admin_id in settings.admin_ids:
            try:
                await bot.send_message(
                    admin_id, f"✅ КотостьЦДЗ запущен · @{me.username}\n\n{changelog(latest=True)}"
                )
                notices.seen.add(admin_id)
            except Exception:
                log.warning("cannot notify admin %s on startup", admin_id)
        try:
            await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
        except TelegramConflictError:
            log.error(
                "CONFLICT: сообщения уже получает другой экземпляр бота "
                "(Render или локальный). Останови один из них — иначе /start "
                "не будет отвечать."
            )
            raise SystemExit(2)
    finally:
        stop_event.set()
        backup_task.cancel()
        try:
            await backup_task
        except (asyncio.CancelledError, Exception):
            pass
        if backup_mod.enabled():
            await backup_mod.upload(db)
        if runner is not None:
            await runner.cleanup()
        await ai.close_client()
        await db.close()
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except SystemExit:
        raise
