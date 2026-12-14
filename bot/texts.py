from __future__ import annotations

import html
from datetime import datetime

from .config import settings
from .db import has_mega, is_forever


def fmt_dt(iso_str: str | None) -> str:
    if not iso_str:
        return "—"
    try:
        return datetime.fromisoformat(iso_str).strftime("%d.%m.%Y %H:%M")
    except ValueError:
        return iso_str


def mega_status(user: dict) -> str:
    if has_mega(user):
        if is_forever(user):
            return "💎 Mega навсегда"
        return f"💎 Mega до <b>{fmt_dt(user['sub_until'])}</b>"
    if user.get("sub_plan") == "mega":
        return "⌛️ Mega истекла"
    return "Оплата за запрос"


def mega_until_text(user: dict) -> str:
    if is_forever(user):
        return "навсегда"
    if has_mega(user):
        return f"до {fmt_dt(user['sub_until'])}"
    return "—"


def full_name(user: dict) -> str:
    parts = [user.get("first_name") or "", user.get("last_name") or ""]
    return " ".join(p for p in parts if p).strip() or "—"


def limit_value_text(limit: int) -> str:
    return "безлимит" if limit <= 0 else f"{limit}"


def start_text(name: str) -> str:
    return (
        f"🐾 <b>Привет, {html.escape(name)}!</b>\n\n"
        "Я КотостьЦДЗ. Помогу разобраться с домашкой и покажу решение по шагам.\n\n"
        "📷 Пришли фото, скрин ЦДЗ или условие текстом.\n"
        "📎 Целую работу можно отправить в PDF или DOCX.\n"
        "📐 Для геометрии добавлю чертёж.\n\n"
        "🎁 <b>Первые 100 запросов бесплатно</b>\n"
        "Затем 1 ₽ за ответ с баланса бота.\n\n"
        "/cdz — найти ЦДЗ   ·   /changelog — что нового"
    )


def help_text(free_limit: int) -> str:
    return (
        "💡 <b>Как получить решение</b>\n\n"
        "📸 Сними всё условие без бликов. Несколько фото одного задания отправь альбомом.\n\n"
        "📚 Для ЦДЗ оставь на скрине логотип МЭШ и название работы. "
        "Подпись «только фото» отключит поиск.\n\n"
        "📎 PDF до 10 страниц или DOCX отправь отдельным файлом до 15 МБ.\n\n"
        "💬 Можно попросить объяснить шаг или решить другим способом. "
        "Это отдельный запрос. Альбом или файл считается одним запросом.\n\n"
        "🎁 100 бесплатных запросов на аккаунт. Затем 1 ₽ за ответ. "
        "Меню и ошибки не расходуют баланс.\n"
        "/balance — баланс   ·   /paysupport — помощь с оплатой"
    )


def wallet_summary(user: dict) -> str:
    remaining = user.get("free_left", 100)
    if user["id"] in settings.admin_ids:
        rate = "🛠 Администратор · без списаний"
    elif has_mega(user):
        rate = f"{mega_status(user)} · без списаний"
    elif remaining:
        rate = "Сначала расходуются бесплатные запросы."
    else:
        rate = "Стоимость ответа — 1 ₽."
    return (
        f"💰 Баланс  <b>{user.get('balance', 0)} ₽</b>\n"
        f"🎁 Бесплатно осталось  <b>{remaining} из 100</b>\n"
        f"{rate}"
    )


def wallet_text(user: dict) -> str:
    return (
        "⭐ <b>Пополнение баланса</b>\n\n" + wallet_summary(user) +
        "\n\n<b>Выбери пакет</b>\n"
        "100 ₽  ·  50 ⭐  ·  100 запросов\n"
        "300 ₽  ·  100 ⭐  ·  300 запросов\n"
        "Для 300 запросов экономия составит 50 ⭐.\n\n"
        "После первых 100 бесплатных запросов каждый ответ стоит 1 ₽. "
        "Это внутренний баланс бота, вывести его нельзя. "
        "Оплата разовая, без автосписаний звёзд.\n\n"
        "Помощь с оплатой /paysupport"
    )


def profile_text(user: dict, used: int, free_limit: int) -> str:
    return (
        f"🐾 <b>{html.escape(full_name(user))}</b>\n"
        f"ID <code>{user['id']}</code>  ·  с {fmt_dt(user['created_at'])[:10]}\n\n"
        f"{wallet_summary(user)}\n\n"
        "📊 <b>Твои решения</b>\n"
        f"За сегодня  <b>{used}</b>   ·   За всё время  <b>{user['solves_total']}</b>"
    )


def sub_text(user: dict, free_limit: int, mega_limit: int) -> str:
    limit = f"{mega_limit} запросов в день" if mega_limit else "без дневного лимита"
    return (
        "💎 <b>КотостьЦДЗ Mega</b>\n\n"
        f"Сейчас  {mega_status(user)}\n\n"
        f"С Mega можно решать задания {limit}. Бесплатные запросы и баланс сохраняются.\n\n"
        f"90 дней  ·  <b>{settings.mega_stars_90} ⭐</b>\n"
        f"Навсегда  ·  <b>{settings.mega_stars_forever} ⭐</b>\n\n"
        "Можно и без подписки. Первые 100 запросов бесплатны, затем 1 ₽ за ответ."
    )


def user_card_text(user: dict, used: int, free_limit: int) -> str:
    username = f"@{user['username']}" if user.get("username") else "—"
    status = "⛔️ Заблокирован" if user.get("is_blocked") else "✅ Активен"
    sub = mega_status(user)

    block_reason = ""
    if user.get("is_blocked") and user.get("block_reason"):
        block_reason = f"\nПричина блока: <i>{user['block_reason']}</i>"

    return (
        "👤 <b>Пользователь</b>\n\n"
        f"🆔 <code>{user['id']}</code>\n"
        f"Имя: <b>{html.escape(full_name(user))}</b> · {username}\n"
        f"Регистрация: {fmt_dt(user['created_at'])}\n"
        f"Последний вход: {fmt_dt(user['last_seen_at'])}\n\n"
        f"Статус: {status}{block_reason}\n"
        f"Подписка: {sub}\n"
        f"Сегодня: <b>{used}</b>\n{wallet_summary(user)}\n"
        f"Всего решений: <b>{user['solves_total']}</b>"
    )


def admin_panel_text(admin_id: int) -> str:
    return (
        "🛠 <b>Админ-панель КотостьЦДЗ</b>\n\n"
        "Выдавай Mega по ID (даже новым пользователям), блокируй и удаляй аккаунты, "
        "смотри пользователей, продажи и статистику.\n\n"
        f"Твой ID: <code>{admin_id}</code>"
    )


def stats_text(stats: dict, free_limit: int, mega_limit: int | None = None) -> str:
    mega_limit_line = ""
    if mega_limit is not None:
        mega_limit_line = (
            f"🎁 100 бесплатных запросов на аккаунт\n"
            f"⚙️ Лимит Mega: <b>{limit_value_text(mega_limit)}</b> в день\n"
        )
    else:
        mega_limit_line = (
            f"🎁 100 бесплатных запросов на аккаунт\n"
        )
    return (
        "📊 <b>Статистика</b>\n\n"
        f"👥 Всего пользователей: <b>{stats['total']}</b>\n"
        f"🆕 Новых сегодня: <b>{stats['new_today']}</b>\n"
        f"🔥 Заходили сегодня: <b>{stats['active_today']}</b>\n"
        f"💎 Mega активных: <b>{stats['mega']}</b>\n"
        f"⛔️ Заблокировано: <b>{stats['blocked']}</b>\n\n"
        f"🧠 Решено сегодня: <b>{stats['solves_today']}</b>\n"
        f"📚 Решено всего: <b>{stats['solves_total']}</b>\n\n"
        f"⭐ Всего оплат: <b>{stats.get('payments', 0)}</b>\n"
        f"🌟 Получено звёзд: <b>{stats.get('stars', 0)}</b>\n\n"
        f"{mega_limit_line}"
        f"🧩 Модель: <code>{settings.ai_model}</code>"
    )


def limit_reached_text(used: int, limit: int) -> str:
    return f"💎 На сегодня использовано {used} из {limit} запросов Mega. Лимит обновится в полночь."
