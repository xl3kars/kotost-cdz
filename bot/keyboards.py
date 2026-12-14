from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from .config import settings
from .db import TOPUPS


def main_menu(is_admin: bool) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="👤 Мой профиль", callback_data="menu:profile")
    kb.button(text="💰 Баланс", callback_data="menu:wallet")
    kb.button(text="🆓 Free · 💎 Mega", callback_data="menu:sub")
    kb.button(text="💡 Как пользоваться", callback_data="menu:help")
    kb.button(text="⚙️ Настройки", callback_data="menu:settings")
    if is_admin:
        kb.button(text="🛠 Админ-панель", callback_data="adm:home")
    kb.adjust(2, 2, 1)
    return kb.as_markup()


def answer_settings(text_only: bool) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for fast, label, mode in ((True, "⚡ Быстрый ответ", "fast"), (False, "🖼 С картинками", "images")):
        mark = "  ✓" if text_only == fast else ""
        kb.button(text=label + mark, callback_data="answers:" + mode)
    kb.button(text="⬅️ В меню", callback_data="menu:home")
    kb.adjust(1)
    return kb.as_markup()


def profile_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="⭐ Пополнить баланс", callback_data="menu:wallet")
    kb.button(text="🆓 Free · 💎 Mega", callback_data="menu:sub")
    kb.button(text="🏠 В меню", callback_data="menu:home")
    kb.adjust(1, 2)
    return kb.as_markup()


def free_limit_menu(uid: int, balance: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    if balance > 0:
        kb.button(text="Оплатить следующий ответ · 1 ₽", callback_data=f"extra:yes:{uid}")
    kb.button(text="💰 Баланс", callback_data="menu:wallet")
    kb.button(text="💎 Mega", callback_data="menu:sub")
    kb.button(text="Подожду до завтра", callback_data=f"extra:no:{uid}")
    kb.adjust(*([1, 2, 1] if balance else [2, 1]))
    return kb.as_markup()


def wallet_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for amount, stars in TOPUPS.items():
        kb.button(text=f"+{amount} ₽  ·  {stars} ⭐", callback_data=f"pay:wallet{amount}")
    kb.button(text="👤 Профиль", callback_data="menu:profile")
    kb.button(text="🏠 В меню", callback_data="menu:home")
    kb.adjust(1, 1, 2)
    return kb.as_markup()


def sub_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(
        text=f"💎 90 дней · {settings.mega_stars_90} ⭐",
        callback_data="pay:90",
    )
    kb.button(
        text=f"♾ Навсегда · {settings.mega_stars_forever} ⭐",
        callback_data="pay:forever",
    )
    kb.button(text="💰 Пополнить баланс", callback_data="menu:wallet")
    kb.button(text="⬅️ В меню", callback_data="menu:home")
    kb.adjust(1, 1, 1, 1)
    return kb.as_markup()


def back_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="⬅️ В меню", callback_data="menu:home")
    return kb.as_markup()


def cancel_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="❌ Отмена", callback_data="adm:cancel")
    return kb.as_markup()


def admin_home_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="📊 Статистика", callback_data="adm:stats")
    kb.button(text="👥 Пользователи", callback_data="adm:users:0")
    kb.button(text="🔎 Найти", callback_data="adm:find")
    kb.button(text="🎁 Выдать Mega", callback_data="adm:grant")
    kb.button(text="⛔️ Блокировки", callback_data="adm:blocked:0")
    kb.button(text="📢 Рассылка", callback_data="adm:cast")
    kb.button(text="⚙️ Лимит Mega", callback_data="adm:limit:mega")
    kb.button(text="⬅️ В меню", callback_data="menu:home")
    kb.adjust(2, 2, 2, 2, 1)
    return kb.as_markup()


def users_list_kb(
    users: list[dict], page: int, total: int, per_page: int = 8
) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for user in users:
        name = " ".join(
            p for p in (user.get("first_name"), user.get("last_name")) if p
        ).strip() or "без имени"
        mark = "⛔️ " if user.get("is_blocked") else ""
        mega = "💎 " if user.get("sub_plan") == "mega" else ""
        kb.button(
            text=f"{mark}{mega}{name} · {user['id']}",
            callback_data=f"adm:u:{user['id']}",
        )
    nav = []
    if page > 0:
        kb.button(text="◀️ Назад", callback_data=f"adm:users:{page - 1}")
        nav.append(1)
    if (page + 1) * per_page < total:
        kb.button(text="Вперёд ▶️", callback_data=f"adm:users:{page + 1}")
        nav.append(1)
    kb.button(text="⬅️ В панель", callback_data="adm:home")
    nav.append(1)
    kb.adjust(*([1] * len(users) + nav))
    return kb.as_markup()


def grant_id_kb(uid: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="🎁 Выдать Mega этому ID", callback_data=f"adm:grantid:{uid}")
    kb.button(text="⬅️ В панель", callback_data="adm:home")
    kb.adjust(1, 1)
    return kb.as_markup()


def user_card_kb(user: dict) -> InlineKeyboardMarkup:
    uid = int(user["id"])
    kb = InlineKeyboardBuilder()
    kb.button(text="7 дней", callback_data=f"adm:mega:{uid}:7")
    kb.button(text="30 дней", callback_data=f"adm:mega:{uid}:30")
    kb.button(text="90 дней", callback_data=f"adm:mega:{uid}:90")
    kb.button(text="365 дней", callback_data=f"adm:mega:{uid}:365")
    kb.button(text="♾ Навсегда", callback_data=f"adm:mega:{uid}:forever")
    kb.button(text="❌ Снять Mega", callback_data=f"adm:unmega:{uid}")
    if user.get("is_blocked"):
        kb.button(text="✅ Разблокировать", callback_data=f"adm:unblock:{uid}")
    else:
        kb.button(text="⛔️ Заблокировать", callback_data=f"adm:block:{uid}")
    kb.button(text="🗑 Удалить", callback_data=f"adm:del:{uid}")
    kb.button(text="🔄 Обновить", callback_data=f"adm:u:{uid}")
    kb.button(text="⬅️ Назад", callback_data="adm:home")
    kb.adjust(3, 2, 1, 3, 1)
    return kb.as_markup()


def delete_confirm_kb(uid: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Да, удалить", callback_data=f"adm:delok:{uid}")
    kb.button(text="❌ Отмена", callback_data=f"adm:u:{uid}")
    kb.adjust(2)
    return kb.as_markup()


def find_results_kb(users: list[dict]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for user in users:
        name = " ".join(
            p for p in (user.get("first_name"), user.get("last_name")) if p
        ).strip() or "без имени"
        mark = "⛔️ " if user.get("is_blocked") else ""
        kb.button(text=f"{mark}{name} · {user['id']}", callback_data=f"adm:u:{user['id']}")
    kb.button(text="⬅️ Назад", callback_data="adm:home")
    rows = [1] * min(len(users), 8) + [1]
    kb.adjust(*rows)
    return kb.as_markup()


def blocked_list_kb(
    users: list[dict], page: int, total: int, per_page: int = 8
) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for user in users:
        name = " ".join(
            p for p in (user.get("first_name"), user.get("last_name")) if p
        ).strip() or "без имени"
        kb.button(text=f"{name} · {user['id']}", callback_data=f"adm:u:{user['id']}")
    nav = []
    if page > 0:
        kb.button(text="◀️ Назад", callback_data=f"adm:blocked:{page - 1}")
        nav.append(1)
    if (page + 1) * per_page < total:
        kb.button(text="Вперёд ▶️", callback_data=f"adm:blocked:{page + 1}")
        nav.append(1)
    kb.button(text="⬅️ В панель", callback_data="adm:home")
    nav.append(1)
    kb.adjust(*([1] * len(users) + nav))
    return kb.as_markup()


def cast_confirm_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Отправить", callback_data="adm:cast_send")
    kb.button(text="❌ Отмена", callback_data="adm:cancel")
    kb.adjust(2)
    return kb.as_markup()
