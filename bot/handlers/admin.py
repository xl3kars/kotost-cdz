from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, F, Router
from aiogram.filters import BaseFilter, Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message, TelegramObject

from ..config import settings
from ..db import Database, has_mega
from ..keyboards import (
    admin_home_kb,
    blocked_list_kb,
    cancel_kb,
    cast_confirm_kb,
    delete_confirm_kb,
    find_results_kb,
    grant_id_kb,
    user_card_kb,
    users_list_kb,
)
from ..texts import (
    admin_panel_text,
    fmt_dt,
    full_name,
    limit_value_text,
    stats_text,
    user_card_text,
)
from ..utils.messages import safe_edit

router = Router(name="admin")
log = logging.getLogger(__name__)

PER_PAGE = 8


class IsAdmin(BaseFilter):
    async def __call__(self, event: TelegramObject) -> bool:
        user = getattr(event, "from_user", None)
        return bool(user and user.id in settings.admin_ids)


router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())


class AdminStates(StatesGroup):
    find_user = State()
    grant_user = State()
    set_limit = State()
    broadcast = State()
    broadcast_confirm = State()


async def _resolve(db: Database, raw: str | None, *, create: bool = False) -> dict | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    for prefix in ("https://t.me/", "http://t.me/", "t.me/"):
        if raw.lower().startswith(prefix):
            raw = raw[len(prefix) :]
            break
    if raw.lstrip("-").isdigit():
        uid = int(raw)
        if uid <= 0 or uid >= 10**16:
            return None
        user = await db.get_user(uid)
        if user is None and create:
            user = await db.ensure_user(uid)
        return user
    users = await db.find_users(raw, limit=10)
    if not users:
        return None
    needle = raw.lstrip("@").lower()
    for user in users:
        if (user.get("username") or "").lower() == needle:
            return user
    return users[0]


async def _notify(bot: Bot, user_id: int, text: str) -> None:
    try:
        await bot.send_message(int(user_id), text)
    except Exception:
        pass


async def _show_card(target, db: Database, user: dict) -> None:
    used = await db.usage_today(int(user["id"]))
    text = user_card_text(user, used, await db.free_limit())
    if isinstance(target, CallbackQuery):
        await safe_edit(target, text, user_card_kb(user))
    else:
        await target.answer(text, reply_markup=user_card_kb(user))


async def _refresh_card(call: CallbackQuery, db: Database, uid: int) -> None:
    user = await db.get_user(uid)
    if user is None:
        await safe_edit(call, "❗️ Пользователь не найден.", admin_home_kb())
        return
    await _show_card(call, db, user)


def _mega_label(days: int | None) -> str:
    return "навсегда" if days is None else f"на {days} дн."


def _until_notice(user: dict, days: int | None) -> str:
    if days is None:
        return "Действует: <b>бессрочно</b>"
    return f"Действует до: <b>{fmt_dt(user['sub_until'])}</b>"


# ---------------------------------------------------------------- navigation


@router.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        admin_panel_text(message.from_user.id), reply_markup=admin_home_kb()
    )


@router.message(Command("cancel"), StateFilter("*"))
async def cmd_cancel(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        admin_panel_text(message.from_user.id), reply_markup=admin_home_kb()
    )


@router.callback_query(F.data == "adm:home")
async def cb_home(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.answer()
    await safe_edit(call, admin_panel_text(call.from_user.id), admin_home_kb())


@router.callback_query(F.data == "adm:cancel")
async def cb_cancel(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.answer("Отменено")
    await safe_edit(call, admin_panel_text(call.from_user.id), admin_home_kb())


@router.message(Command("id"))
async def cmd_id(message: Message) -> None:
    await message.answer(f"🆔 Твой ID: <code>{message.from_user.id}</code>")


# ---------------------------------------------------------------- stats


async def _stats_payload(db: Database) -> tuple[str, object]:
    stats = await db.stats()
    return (
        stats_text(stats, await db.free_limit(), await db.mega_limit()),
        admin_home_kb(),
    )


@router.message(Command("stats"))
async def cmd_stats(message: Message, db: Database) -> None:
    text, kb = await _stats_payload(db)
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data == "adm:stats")
async def cb_stats(call: CallbackQuery, db: Database) -> None:
    await call.answer()
    text, kb = await _stats_payload(db)
    await safe_edit(call, text, kb)


# ---------------------------------------------------------------- find / grant


@router.callback_query(F.data == "adm:find")
async def cb_find(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.find_user)
    await call.answer()
    await safe_edit(
        call,
        "🔎 <b>Поиск пользователя</b>\n\n"
        "Отправь ID, @username или имя. Для отмены — кнопка ниже.",
        cancel_kb(),
    )


@router.message(AdminStates.find_user, F.text)
async def state_find(message: Message, db: Database) -> None:
    raw = (message.text or "").strip()
    users = await db.find_users(raw, limit=8)
    if not users:
        if raw.lstrip("-").isdigit() and 0 < int(raw) < 10**16:
            uid = int(raw)
            await message.answer(
                "😕 В базе такого ID пока нет — человек ещё не писал боту.\n\n"
                "Но подписку можно выдать заранее:",
                reply_markup=grant_id_kb(uid),
            )
            return
        await message.answer(
            "😕 Никого не нашёл. Попробуй точный ID или @username.",
            reply_markup=cancel_kb(),
        )
        return
    await message.answer(
        f"Найдено: <b>{len(users)}</b>. Выбери пользователя:",
        reply_markup=find_results_kb(users),
    )


@router.callback_query(F.data == "adm:grant")
async def cb_grant(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.grant_user)
    await call.answer()
    await safe_edit(
        call,
        "🎁 <b>Выдать Mega</b>\n\n"
        "Отправь ID или @username.\n"
        "ID можно ввести даже если человек ещё не писал боту — подписка сохранится "
        "и включится при первом /start.",
        cancel_kb(),
    )


@router.message(AdminStates.grant_user, F.text)
async def state_grant(message: Message, db: Database, state: FSMContext) -> None:
    user = await _resolve(db, message.text, create=True)
    if user is None:
        await message.answer(
            "😕 Пользователь не найден. Проверь ID (только цифры) или @username.",
            reply_markup=cancel_kb(),
        )
        return
    await state.clear()
    await message.answer("Выбери срок подписки для этого пользователя 👇")
    await _show_card(message, db, user)


@router.callback_query(F.data.startswith("adm:grantid:"))
async def cb_grant_id(call: CallbackQuery, db: Database) -> None:
    uid = int(call.data.split(":")[2])
    user = await db.ensure_user(uid)
    await call.answer("ID добавлен")
    await _show_card(call, db, user)


@router.callback_query(F.data.startswith("adm:users:"))
async def cb_users(call: CallbackQuery, db: Database) -> None:
    page = max(0, int(call.data.split(":")[2]))
    users, total = await db.list_users(page * PER_PAGE, PER_PAGE)
    await call.answer()
    if not users:
        await safe_edit(
            call,
            "👥 <b>Пользователи</b>\n\nПока никого нет.",
            admin_home_kb(),
        )
        return
    await safe_edit(
        call,
        f"👥 <b>Пользователи</b> · всего {total}\n\n"
        f"Страница {page + 1}. Выбери пользователя:",
        users_list_kb(users, page, total, PER_PAGE),
    )


# ---------------------------------------------------------------- user card


@router.callback_query(F.data.startswith("adm:u:"))
async def cb_user(call: CallbackQuery, db: Database, state: FSMContext) -> None:
    await state.clear()
    uid = int(call.data.split(":")[2])
    user = await db.get_user(uid)
    if user is None:
        await call.answer("Пользователь не найден", show_alert=True)
        return
    await call.answer()
    await _show_card(call, db, user)


@router.callback_query(F.data.startswith("adm:mega:"))
async def cb_mega(call: CallbackQuery, db: Database, bot: Bot) -> None:
    _, _, uid_raw, days_raw = call.data.split(":")
    uid = int(uid_raw)
    days = None if days_raw == "forever" else int(days_raw)
    user = await db.grant_mega(uid, days)
    if user is None:
        await call.answer("Пользователь не найден", show_alert=True)
        return
    await call.answer(f"💎 Mega выдана {_mega_label(days)}")
    await _refresh_card(call, db, uid)
    await _notify(
        bot,
        uid,
        f"💎 <b>Тебе активирована подписка Mega</b> {_mega_label(days)}.\n"
        f"{_until_notice(user, days)}\n\n"
        "Теперь можно решать без дневного лимита.",
    )


@router.callback_query(F.data.startswith("adm:unmega:"))
async def cb_unmega(call: CallbackQuery, db: Database, bot: Bot) -> None:
    uid = int(call.data.split(":")[2])
    user = await db.revoke_mega(uid)
    if user is None:
        await call.answer("Пользователь не найден", show_alert=True)
        return
    await call.answer("Mega снята")
    await _refresh_card(call, db, uid)
    await _notify(bot, uid, "ℹ️ Подписка Mega снята администратором.")


@router.callback_query(F.data.startswith("adm:block:"))
async def cb_block(call: CallbackQuery, db: Database, bot: Bot) -> None:
    uid = int(call.data.split(":")[2])
    user = await db.set_blocked(uid, True, "admin")
    if user is None:
        await call.answer("Пользователь не найден", show_alert=True)
        return
    await call.answer("Пользователь заблокирован")
    await _refresh_card(call, db, uid)
    await _notify(
        bot, uid, "🚫 Твой доступ к КотостьЦДЗ заблокирован администратором."
    )


@router.callback_query(F.data.startswith("adm:unblock:"))
async def cb_unblock(call: CallbackQuery, db: Database, bot: Bot) -> None:
    uid = int(call.data.split(":")[2])
    user = await db.set_blocked(uid, False)
    if user is None:
        await call.answer("Пользователь не найден", show_alert=True)
        return
    await call.answer("Пользователь разблокирован")
    await _refresh_card(call, db, uid)
    await _notify(bot, uid, "✅ Доступ к КотостьЦДЗ восстановлен.")


@router.callback_query(F.data.startswith("adm:del:"))
async def cb_del(call: CallbackQuery) -> None:
    uid = int(call.data.split(":")[2])
    await call.answer()
    await safe_edit(
        call,
        f"🗑 <b>Удалить аккаунт</b>\n\nID: <code>{uid}</code>\n\n"
        "Пользователь, его история и подписка будут удалены безвозвратно. "
        "После этого он сможет зарегистрироваться заново через /start.",
        delete_confirm_kb(uid),
    )


@router.callback_query(F.data.startswith("adm:delok:"))
async def cb_delok(call: CallbackQuery, db: Database, bot: Bot) -> None:
    uid = int(call.data.split(":")[2])
    await db.delete_user(uid)
    await call.answer("Аккаунт удалён")
    await safe_edit(
        call,
        f"🗑 Аккаунт <code>{uid}</code> удалён.",
        admin_home_kb(),
    )
    await _notify(bot, uid, "🗑 Твой аккаунт удалён из КотостьЦДЗ. Напиши /start, чтобы начать заново.")


# ---------------------------------------------------------------- blocked list


@router.callback_query(F.data.startswith("adm:blocked:"))
async def cb_blocked(call: CallbackQuery, db: Database) -> None:
    page = max(0, int(call.data.split(":")[2]))
    users, total = await db.list_blocked(page * PER_PAGE, PER_PAGE)
    await call.answer()
    if not users:
        await safe_edit(
            call,
            "⛔️ <b>Заблокированные</b>\n\nСписок пуст.",
            admin_home_kb(),
        )
        return
    await safe_edit(
        call,
        f"⛔️ <b>Заблокированные</b> · всего {total}\n\n"
        f"Страница {page + 1}. Выбери пользователя:",
        blocked_list_kb(users, page, total, PER_PAGE),
    )


# ---------------------------------------------------------------- free limit


@router.callback_query(F.data.startswith("adm:limit:"))
async def cb_limit(
    call: CallbackQuery, db: Database, state: FSMContext
) -> None:
    kind = (call.data or "").split(":", 2)[2]
    if kind == "mega":
        key, title, current = "mega_daily_limit", "Mega", await db.mega_limit()
    else:
        await call.answer("Теперь каждому доступно 100 бесплатных запросов на аккаунт.", show_alert=True)
        return
    await state.set_state(AdminStates.set_limit)
    await state.update_data(limit_key=key, limit_title=title)
    await call.answer()
    await safe_edit(
        call,
        f"⚙️ <b>Лимит {title}</b>\n\n"
        f"Сейчас: <b>{limit_value_text(current)}</b> в день.\n\n"
        "Отправь новое значение целым числом. <b>0</b> — без лимита.",
        cancel_kb(),
    )


@router.message(AdminStates.set_limit, F.text)
async def state_limit(message: Message, db: Database, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer("Нужно целое число от 0 до 1000.", reply_markup=cancel_kb())
        return
    value = int(raw)
    if value > 1000:
        await message.answer("Слишком много. Максимум 1000.", reply_markup=cancel_kb())
        return
    data = await state.get_data()
    key = str(data.get("limit_key") or "free_daily_limit")
    title = str(data.get("limit_title") or "Free")
    await db.set_setting(key, str(value))
    await state.clear()
    await message.answer(
        f"✅ Лимит {title} обновлён: <b>{'безлимит' if value == 0 else value}</b> в день.",
        reply_markup=admin_home_kb(),
    )


# ---------------------------------------------------------------- broadcast


@router.callback_query(F.data == "adm:cast")
async def cb_cast(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.broadcast)
    await call.answer()
    await safe_edit(
        call,
        "📢 <b>Рассылка</b>\n\n"
        "Отправь сообщение (текст, фото, видео), которое получат все "
        "незаблокированные пользователи.",
        cancel_kb(),
    )


@router.message(AdminStates.broadcast)
async def state_cast_prepare(message: Message, db: Database, state: FSMContext) -> None:
    count = len(await db.all_user_ids())
    await state.update_data(cast_chat=message.chat.id, cast_msg=message.message_id)
    await state.set_state(AdminStates.broadcast_confirm)
    await message.answer(
        f"Получателей: <b>{count}</b>.\nОтправляем?",
        reply_markup=cast_confirm_kb(),
    )


@router.callback_query(AdminStates.broadcast_confirm, F.data == "adm:cast_send")
async def cb_cast_send(
    call: CallbackQuery, db: Database, bot: Bot, state: FSMContext
) -> None:
    data = await state.get_data()
    await state.clear()
    await call.answer()
    cast_chat = data.get("cast_chat")
    cast_msg = data.get("cast_msg")
    if not cast_chat or not cast_msg:
        await safe_edit(call, "❗️ Сообщение для рассылки потеряно.", admin_home_kb())
        return
    ids = await db.all_user_ids()
    status = call.message
    if status is not None:
        try:
            await status.edit_text(f"📢 Рассылка: 0 / {len(ids)}…")
        except Exception:
            status = None
    ok = fail = 0
    for index, uid in enumerate(ids, start=1):
        try:
            await bot.copy_message(
                chat_id=uid, from_chat_id=cast_chat, message_id=cast_msg
            )
            ok += 1
        except Exception:
            fail += 1
        if index % 25 == 0 and status is not None:
            try:
                await status.edit_text(f"📢 Рассылка: {index} / {len(ids)}…")
            except Exception:
                pass
        await asyncio.sleep(0.05)
    text = (
        "✅ <b>Рассылка завершена</b>\n\n"
        f"Доставлено: <b>{ok}</b>\n"
        f"Не доставлено: <b>{fail}</b>"
    )
    if status is not None:
        await safe_edit(call, text, admin_home_kb())
    elif call.message is not None:
        await call.message.answer(text, reply_markup=admin_home_kb())


# ---------------------------------------------------------------- quick commands


def _usage_hint() -> str:
    return (
        "Использование:\n"
        "<code>/grant &lt;id|@user&gt; &lt;дней|forever&gt;</code>\n"
        "<code>/unmega &lt;id|@user&gt;</code>\n"
        "<code>/block &lt;id|@user&gt;</code>\n"
        "<code>/unblock &lt;id|@user&gt;</code>\n"
        "<code>/del &lt;id|@user&gt;</code>"
    )


@router.message(Command("grant"))
async def cmd_grant(message: Message, db: Database, bot: Bot) -> None:
    parts = (message.text or "").split()
    if len(parts) < 3:
        await message.answer(_usage_hint())
        return
    user = await _resolve(db, parts[1], create=True)
    if user is None:
        await message.answer("Пользователь не найден.")
        return
    raw_days = parts[2].lower()
    if raw_days in {"forever", "inf", "0"}:
        days: int | None = None
    else:
        try:
            days = int(raw_days)
        except ValueError:
            await message.answer(_usage_hint())
            return
    updated = await db.grant_mega(int(user["id"]), days)
    if updated is None:
        await message.answer("Пользователь не найден.")
        return
    await message.answer(
        f"💎 Mega выдана пользователю <code>{user['id']}</code> "
        f"{_mega_label(days)}.\n{_until_notice(updated, days)}"
    )
    await _notify(
        bot,
        int(user["id"]),
        f"💎 <b>Тебе активирована подписка Mega</b> {_mega_label(days)}.\n"
        f"{_until_notice(updated, days)}",
    )


@router.message(Command("unmega"))
async def cmd_unmega(message: Message, db: Database) -> None:
    parts = (message.text or "").split()
    if len(parts) < 2:
        await message.answer(_usage_hint())
        return
    user = await _resolve(db, parts[1])
    if user is None:
        await message.answer("Пользователь не найден.")
        return
    await db.revoke_mega(int(user["id"]))
    await message.answer(f"✅ С пользователя <code>{user['id']}</code> снята Mega.")


@router.message(Command("block"))
async def cmd_block(message: Message, db: Database, bot: Bot) -> None:
    parts = (message.text or "").split()
    if len(parts) < 2:
        await message.answer(_usage_hint())
        return
    user = await _resolve(db, parts[1])
    if user is None:
        await message.answer("Пользователь не найден.")
        return
    await db.set_blocked(int(user["id"]), True, "admin")
    await message.answer(f"⛔️ Пользователь <code>{user['id']}</code> заблокирован.")
    await _notify(
        bot,
        int(user["id"]),
        "🚫 Твой доступ к КотостьЦДЗ заблокирован администратором.",
    )


@router.message(Command("unblock"))
async def cmd_unblock(message: Message, db: Database, bot: Bot) -> None:
    parts = (message.text or "").split()
    if len(parts) < 2:
        await message.answer(_usage_hint())
        return
    user = await _resolve(db, parts[1])
    if user is None:
        await message.answer("Пользователь не найден.")
        return
    await db.set_blocked(int(user["id"]), False)
    await message.answer(f"✅ Пользователь <code>{user['id']}</code> разблокирован.")
    await _notify(bot, int(user["id"]), "✅ Доступ к КотостьЦДЗ восстановлен.")


@router.message(Command("del"))
async def cmd_del(message: Message, db: Database) -> None:
    parts = (message.text or "").split()
    if len(parts) < 2:
        await message.answer(_usage_hint())
        return
    user = await _resolve(db, parts[1])
    if user is None:
        await message.answer("Пользователь не найден.")
        return
    uid = int(user["id"])
    await message.answer(
        f"🗑 Удалить <b>{full_name(user)}</b> (<code>{uid}</code>)?\n"
        "Действие необратимо.",
        reply_markup=delete_confirm_kb(uid),
    )
