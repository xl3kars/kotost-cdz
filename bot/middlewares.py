from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware, Bot
from aiogram.types import CallbackQuery, Message, TelegramObject, User

from .config import settings
from .db import Database

log = logging.getLogger(__name__)


class AccessMiddleware(BaseMiddleware):
    """Регистрирует пользователя и не пускает заблокированных."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self._notified: dict[int, float] = {}

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        tg_user: User | None = data.get("event_from_user")
        data["db"] = self.db
        if tg_user is None or tg_user.is_bot:
            return await handler(event, data)

        user = await self.db.upsert_user(
            tg_user.id, tg_user.username, tg_user.first_name, tg_user.last_name
        )
        data["user"] = user

        if user["is_blocked"] and tg_user.id not in settings.admin_ids:
            if getattr(event, "successful_payment", None) is not None:
                # Оплаченный счёт нельзя терять из-за блокировки: подписку начислим.
                return await handler(event, data)
            now = time.monotonic()
            if now - self._notified.get(tg_user.id, 0.0) > 60:
                self._notified[tg_user.id] = now
                text = "🚫 Твой доступ к КотостьЦДЗ заблокирован администратором."
                try:
                    if isinstance(event, CallbackQuery):
                        await event.answer(text, show_alert=True)
                    elif isinstance(event, Message):
                        await event.answer(text)
                except Exception:  # pragma: no cover
                    log.debug("failed to notify blocked user %s", tg_user.id)
            return None

        return await handler(event, data)


class AlbumMiddleware(BaseMiddleware):
    """Собирает фото одного альбома в один запрос к ИИ."""

    def __init__(self, latency: float = 1.0) -> None:
        self.latency = latency
        self.albums: dict[tuple[int, str], list[Message]] = defaultdict(list)
        self.tasks: dict[tuple[int, str], asyncio.Task] = {}

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if not isinstance(event, Message) or not event.media_group_id:
            return await handler(event, data)

        key = (event.chat.id, event.media_group_id)
        self.albums[key].append(event)

        old = self.tasks.pop(key, None)
        if old is not None:
            old.cancel()

        async def dispatch() -> None:
            try:
                await asyncio.sleep(self.latency)
            except asyncio.CancelledError:
                return
            messages = self.albums.pop(key, [])
            self.tasks.pop(key, None)
            if not messages:
                return
            payload = dict(data)
            payload["album"] = messages
            try:
                await handler(messages[-1], payload)
            except Exception:  # pragma: no cover
                log.exception("album dispatch failed")

        self.tasks[key] = asyncio.create_task(dispatch())
        return None
