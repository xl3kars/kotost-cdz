from __future__ import annotations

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
    return "🆓 Бесплатная"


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
        f"<b>Привет, {name}!</b> 🤖\n\n"
        "Я — <b>КотостьЦДЗ</b>, твой ИИ-помощник с домашкой.\n\n"
        "📸 Отправь <b>фото или скриншот задания</b> — даже рукописный текст — "
        "я прочитаю и решу.\n"
        "✍️ Или напиши условие обычным текстом.\n\n"
        "<b>Что умею:</b>\n"
        "• математика, физика, химия, языки, история и другое\n"
        "• степени и корни: x², m¹⁰, √x, ∛8, 10⁻³\n"
        "• дроби: ½, ⅔, ⅞, 5⁄8 и алгебраические дроби\n"
        "• помню прошлое задание: «переделай», «объясни подробнее»\n"
        "• рисую чертежи и картинки: «нарисуй чертёж» — решение и чертёж "
        "придут одним сообщением\n"
        "• оформляю формулы моноширинным стилем, а ответ — с галочкой ✅\n"
        "• скрин ЦДЗ МЭШ — спрошу название работы\n"
        "• PDF до 10 страниц или DOCX — решу задания по порядку\n"
        "• несколько фото одного задания — отправляй альбомом\n"
        "• пошаговое решение с пояснениями\n\n"
        "💎 Mega — без дневного лимита. Оплата звёздами Telegram.\n\n"
        "Выбери действие кнопкой ниже 👇"
    )


def help_text(free_limit: int) -> str:
    return (
        "ℹ️ <b>Как пользоваться</b>\n\n"
        "Можно прислать PDF или DOCX до 15 МБ. Для PDF максимум 10 страниц.\n"
        "Для ЦДЗ оставь на скрине логотип МЭШ. Подпись «только фото» отключает поиск.\n"
        "1. Отправь фото задания: скриншот, фото страницы или рукопись.\n"
        "2. Можно отправить несколько фото одним альбомом — я учту все.\n"
        "3. Либо просто напиши условие текстом.\n"
        "4. Через несколько секунд придёт решение с шагами.\n\n"
        "<b>Советы:</b>\n"
        "• Снимай ровно и без бликов — так точнее распознаётся почерк.\n"
        "• Если что-то не читается, добавь это в подпись к фото.\n"
        "• Степени и корни можно писать как x^2, √x — в решении оформлю красиво.\n"
        "• Дроби пиши как 1/2 или 3/4 — я оформлю их как ½ и ¾.\n\n"
        "<b>Продолжение диалога:</b>\n"
        "• «переделай задание», «реши другим способом», «объясни подробнее» — "
        "я помню прошлое задание и не попрошу прислать его заново.\n"
        "• «нарисуй чертёж» или «нарисуй картинку» — пришлю изображение "
        "вместе с решением в одном сообщении; на картинке будет подпись "
        "@kotostcdz_bot.\n\n"
        f"Лимит Free: <b>{limit_value_text(free_limit)}</b> заданий в день.\n"
        "💎 Mega снимает лимит. Оформить можно звёздами Telegram в разделе «Подписка»."
    )


def profile_text(user: dict, used: int, free_limit: int) -> str:
    if has_mega(user):
        sub = mega_status(user)
        limit = "безлимит"
    elif user.get("sub_plan") == "mega":
        sub = "⌛️ Mega истекла"
        limit = limit_value_text(free_limit)
    else:
        sub = "🆓 Бесплатная"
        limit = limit_value_text(free_limit)

    return (
        f"👤 <b>{full_name(user)}</b>\n"
        f"🆔 <code>{user['id']}</code>\n\n"
        f"Тариф: {sub}\n"
        f"Сегодня: <b>{used}</b> / {limit}\n"
        f"Всего решено: <b>{user['solves_total']}</b>\n"
        f"В боте с: {fmt_dt(user['created_at'])}"
    )


def sub_text(user: dict, free_limit: int, mega_limit: int) -> str:
    if has_mega(user):
        current = mega_status(user)
    elif user.get("sub_plan") == "mega":
        current = "⌛️ Mega истекла"
    else:
        current = "🆓 Free"
    mega_tasks = (
        "без дневного лимита" if mega_limit <= 0 else f"{mega_limit} заданий в день"
    )
    return (
        "💎 <b>Подписка КотостьЦДЗ</b>\n\n"
        "🆓 <b>Free</b>\n"
        f"• {limit_value_text(free_limit)} заданий в день\n"
        "• все предметы и распознавание почерка\n\n"
        "💎 <b>Mega</b>\n"
        f"• {mega_tasks}\n"
        "• приоритетная обработка\n\n"
        "⭐ <b>Оплата звёздами Telegram</b>\n"
        f"• Mega на 90 дней — <b>{settings.mega_stars_90}</b> ⭐\n"
        f"• Mega навсегда — <b>{settings.mega_stars_forever}</b> ⭐\n\n"
        f"Сейчас у тебя: {current}\n\n"
        "Нажми кнопку ниже — звёзды спишутся с баланса Telegram."
    )


def user_card_text(user: dict, used: int, free_limit: int) -> str:
    username = f"@{user['username']}" if user.get("username") else "—"
    status = "⛔️ Заблокирован" if user.get("is_blocked") else "✅ Активен"
    if has_mega(user):
        sub = mega_status(user)
        limit = "безлимит"
    elif user.get("sub_plan") == "mega":
        sub = "⌛️ Mega истекла"
        limit = limit_value_text(free_limit)
    else:
        sub = "🆓 Free"
        limit = limit_value_text(free_limit)

    block_reason = ""
    if user.get("is_blocked") and user.get("block_reason"):
        block_reason = f"\nПричина блока: <i>{user['block_reason']}</i>"

    return (
        "👤 <b>Пользователь</b>\n\n"
        f"🆔 <code>{user['id']}</code>\n"
        f"Имя: <b>{full_name(user)}</b> · {username}\n"
        f"Регистрация: {fmt_dt(user['created_at'])}\n"
        f"Последний вход: {fmt_dt(user['last_seen_at'])}\n\n"
        f"Статус: {status}{block_reason}\n"
        f"Подписка: {sub}\n"
        f"Сегодня: <b>{used}</b> / {limit}\n"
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
            f"⚙️ Лимит Free: <b>{limit_value_text(free_limit)}</b> в день\n"
            f"⚙️ Лимит Mega: <b>{limit_value_text(mega_limit)}</b> в день\n"
        )
    else:
        mega_limit_line = (
            f"⚙️ Лимит Free: <b>{limit_value_text(free_limit)}</b> в день\n"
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
        f"⭐ Продаж Mega: <b>{stats.get('payments', 0)}</b>\n"
        f"🌟 Получено звёзд: <b>{stats.get('stars', 0)}</b>\n\n"
        f"{mega_limit_line}"
        f"🧩 Модель: <code>{settings.ai_model}</code>"
    )


def limit_reached_text(used: int, limit: int) -> str:
    return (
        "🚫 <b>Дневной лимит исчерпан</b>\n\n"
        f"Бесплатный тариф: <b>{used} / {limit}</b> заданий.\n"
        "Лимит обновится в 00:00 по МСК.\n\n"
        "💎 <b>Mega</b> снимает ограничение.\n"
        f"Оформить за звёзды: 90 дней — <b>{settings.mega_stars_90}</b> ⭐, "
        f"навсегда — <b>{settings.mega_stars_forever}</b> ⭐.\n"
        "Открой «Подписка» в меню."
    )
