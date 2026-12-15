"""Обновляйте список сверху перед выпуском новой версии."""
from __future__ import annotations

import logging

from aiogram import BaseMiddleware
from aiogram.types import Message

log = logging.getLogger(__name__)

RELEASES = (
    ("15 декабря 2026 · ЦДЗ по скриншоту", (
        "📚 Решаю задания прямо со скрина и присылаю ответ с картинкой. Название, класс и предмет вводить не нужно.",
    )),
    ("15 декабря 2026 · Подарок первым 50 пользователям", (
        "🎁 Первые 50 пользователей получают 90 дней Mega бесплатно. Действующая подписка продлевается, а бессрочная остаётся навсегда. Проверь свой тариф в /profile.",
    )),
    ("15 декабря 2026 · Настройки ответов", (
        "В /settings можно выбрать быстрый ответ текстом или решение с картинками и чертежами. Бот запомнит твой выбор.",
    )),
    ("15 декабря 2026 · Free и Mega", (
        "Остались два тарифа. Free даёт 20 запросов в день с обновлением в полночь по Москве. Mega можно подключить за звёзды.",
        "Оплата отдельных ответов отключена. По вопросам прошлых платежей — /paysupport.",
    )),
    ("14 декабря 2026", (
        "Решение приходит вместе с картинкой. Длинный текст продолжается под ней. Для геометрии бот готовит ответ и чертёж за один запрос, когда это возможно.",
        "В решении дроби записаны с горизонтальной чертой. На изображениях появились повторяющиеся водяные знаки.",
        "После перезапуска при первом сообщении в личном чате появится список изменений. Посмотреть его снова можно командой /changelog.",
        "Бот распознаёт скриншоты ЦДЗ МЭШ и спрашивает название работы. Если вариант не найден, решает видимое задание.",
        "Можно прислать PDF до 10 страниц или Word (.docx). Бот разберёт задания по порядку.",
        "Подпись «только фото» отключает поиск ЦДЗ для этого снимка.",
    )),
)


def changelog(*, latest=False):
    sections = ["✨ <b>Что нового в КотостьЦДЗ</b>"]
    for date, changes in (RELEASES[:1] if latest else RELEASES):
        sections.append(f"<b>{date}</b>\n" + "\n".join(f"• {item}" for item in changes))
    return "\n\n".join(sections)


class ReleaseNotice(BaseMiddleware):
    """One automatic notice per private chat and process lifetime."""

    def __init__(self):
        self.seen: set[int] = set()

    async def __call__(self, handler, event, data):
        if (isinstance(event, Message) and event.chat.type == "private"
                and (event.text or event.photo or event.document)):
            uid = event.chat.id
            command = (event.text or "").partition(" ")[0].partition("@")[0]
            if command == "/changelog":
                self.seen.add(uid)
            elif uid not in self.seen:
                self.seen.add(uid)
                try:
                    await event.answer(changelog(latest=True), disable_notification=True)
                except Exception:
                    self.seen.discard(uid)
                    log.warning("Could not display release notice for %s", uid)
        return await handler(event, data)
