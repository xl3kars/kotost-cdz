from __future__ import annotations

import asyncio
import html
import logging
import re
import time
from collections import deque
from io import BytesIO

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from .. import ai
from ..config import settings
from ..db import Database, has_mega
from ..keyboards import back_menu, main_menu, sub_menu
from ..texts import (
    help_text,
    limit_reached_text,
    profile_text,
    start_text,
    sub_text,
)
from ..utils.images import prepare_image
from ..utils.messages import safe_edit, split_message, strip_html

router = Router(name="user")
log = logging.getLogger(__name__)

_last_request: dict[int, float] = {}
_locks: dict[int, asyncio.Lock] = {}

# Память диалога: последние 3 пары «вопрос — ответ», чтобы понимать
# продолжения вроде «переделай», «нарисуй чертёж», «объясни подробнее».
_DIALOG_MAX = 6
_dialog: dict[int, deque[tuple[str, str]]] = {}

# Просьбы нарисовать картинку/чертёж. Специально не ловим слово «схема»
# отдельно, чтобы не срабатывать на «схема реакции» в химии.
_DRAW_RE = re.compile(
    r"(нарису|нарис|начерти|черт[её]ж|изобраз|построй\s+график|построй\s+диаграмм|"
    r"картинк|рисун[оа]к|диаграмм|\bdraw\b|\bimage\b)",
    re.I,
)


def _lock(user_id: int) -> asyncio.Lock:
    return _locks.setdefault(user_id, asyncio.Lock())


def _get_history(user_id: int) -> list[dict]:
    return [
        {"role": role, "text": text}
        for role, text in _dialog.get(user_id, ())
    ]


def _remember(user_id: int, role: str, text: str) -> None:
    cleaned = strip_html(text or "").strip()
    if not cleaned:
        return
    _dialog.setdefault(user_id, deque(maxlen=_DIALOG_MAX)).append(
        (role, cleaned[:2000])
    )


def _wants_drawing(text: str) -> bool:
    return bool(text and _DRAW_RE.search(text))


async def _handle_task(
    message: Message,
    bot: Bot,
    db: Database,
    user: dict,
    *,
    images: list[bytes] | None = None,
    note: str | None = None,
    kind: str = "text",
) -> None:
    uid = int(user["id"])
    is_admin = uid in settings.admin_ids
    lock = _lock(uid)

    if lock.locked():
        await message.answer("⏳ Я ещё решаю предыдущее задание, секунду…")
        return

    async with lock:
        if not is_admin and settings.cooldown_sec > 0:
            left = settings.cooldown_sec - (time.monotonic() - _last_request.get(uid, 0.0))
            if left > 0:
                await message.answer(f"⏱ Подожди ещё {int(left) + 1} сек.")
                return

        used = await db.usage_today(uid)
        free_limit = await db.free_limit()
        mega_limit = await db.mega_limit()
        if not is_admin:
            limit = mega_limit if has_mega(user) else free_limit
            if limit > 0 and used >= limit:
                await message.answer(
                    limit_reached_text(used, limit), reply_markup=sub_menu()
                )
                return

        if note and len(note) > 4000:
            note = note[:4000]

        task_text = (note or "").strip()
        history = _get_history(uid)
        wants_draw = _wants_drawing(task_text)
        # Короткая просьба «нарисуй чертёж» без нового условия — рисуем по истории.
        followup_draw = (
            wants_draw and not images and len(task_text) <= 160 and bool(history)
        )

        if followup_draw:
            status = await message.answer("🎨 <i>Рисую…</i>")
            try:
                await bot.send_chat_action(message.chat.id, "upload_photo")
            except Exception:
                pass
            started = time.monotonic()
            try:
                image, caption = await ai.figure(task_text, history)
            except Exception as exc:  # noqa: BLE001
                duration_ms = int((time.monotonic() - started) * 1000)
                log.exception("figure error (user=%s)", uid)
                await db.log_solve(
                    uid, "draw", settings.ai_model, False, str(exc)[:500], duration_ms
                )
                try:
                    await status.edit_text(
                        "😔 <b>Не получилось нарисовать</b>\n\n"
                        "Попробуй ещё раз или опиши, что именно изобразить."
                    )
                except TelegramBadRequest:
                    pass
                return

            duration_ms = int((time.monotonic() - started) * 1000)
            try:
                await message.answer_photo(
                    BufferedInputFile(image, filename="figure.png"),
                    caption=caption,
                    parse_mode=None,
                )
            except Exception:
                log.exception("failed to send drawing (user=%s)", uid)
                await message.answer("😔 Чертёж готов, но не удалось отправить картинку.")
            try:
                await status.delete()
            except Exception:
                pass

            _last_request[uid] = time.monotonic()
            await db.usage_inc(uid)
            await db.inc_solves(uid)
            await db.log_solve(uid, "draw", settings.ai_model, True, None, duration_ms)
            _remember(uid, "user", task_text)
            _remember(uid, "assistant", caption)
            log.info("drew user=%s ms=%s", uid, duration_ms)
            return

        status = await message.answer("⏳ <i>Смотрю задание…</i>")
        try:
            await bot.send_chat_action(message.chat.id, "typing")
        except Exception:
            pass

        started = time.monotonic()
        try:
            answer = await ai.solve(images or [], note, history=history)
        except Exception as exc:  # noqa: BLE001 - показываем пользователю понятный текст
            duration_ms = int((time.monotonic() - started) * 1000)
            log.exception("AI error (user=%s)", uid)
            await db.log_solve(
                uid, kind, settings.ai_model, False, str(exc)[:500], duration_ms
            )
            try:
                await status.edit_text(
                    "😔 <b>Не получилось решить</b>\n\n"
                    "Похоже, временный сбой ИИ. Попробуй ещё раз через минуту.\n"
                    "Если повторяется — напиши администратору."
                )
            except TelegramBadRequest:
                pass
            for admin_id in settings.admin_ids:
                try:
                    await bot.send_message(
                        admin_id,
                        f"⚠️ Ошибка ИИ (user <code>{uid}</code>):\n"
                        f"<code>{html.escape(str(exc))[:350]}</code>",
                    )
                except Exception:
                    pass
            return

        duration_ms = int((time.monotonic() - started) * 1000)
        _last_request[uid] = time.monotonic()
        await db.usage_inc(uid)
        await db.inc_solves(uid)
        await db.log_solve(uid, kind, settings.ai_model, True, None, duration_ms)
        log.info("solved user=%s kind=%s ms=%s", uid, kind, duration_ms)

        _remember(
            uid,
            "user",
            ("Фото задания" + (f": {task_text}" if task_text else ""))
            if images
            else task_text,
        )
        _remember(uid, "assistant", answer)

        chunks = split_message(answer)
        try:
            await status.edit_text(chunks[0])
        except TelegramBadRequest:
            await status.edit_text(strip_html(chunks[0]))
        for chunk in chunks[1:]:
            try:
                await message.answer(chunk)
            except TelegramBadRequest:
                await message.answer(strip_html(chunk))

        # Если в задании просили ещё и чертёж — прикрепляем картинку к решению.
        if wants_draw:
            try:
                await bot.send_chat_action(message.chat.id, "upload_photo")
                image, caption = await ai.figure(task_text, _get_history(uid))
                await message.answer_photo(
                    BufferedInputFile(image, filename="figure.png"),
                    caption=caption,
                    parse_mode=None,
                )
                _remember(uid, "assistant", caption)
            except Exception:
                log.exception("failed to draw after solve (user=%s)", uid)
                try:
                    await message.answer(
                        "✏️ Решение выше. Чертёж не получился — попроси "
                        "«нарисуй чертёж» ещё раз."
                    )
                except Exception:
                    pass


@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    is_admin = bool(message.from_user and message.from_user.id in settings.admin_ids)
    name = (message.from_user.first_name if message.from_user else "") or "друг"
    await message.answer(start_text(name), reply_markup=main_menu(is_admin))


@router.message(Command("help"))
async def cmd_help(message: Message, db: Database) -> None:
    await message.answer(
        help_text(await db.free_limit()),
        reply_markup=back_menu(),
    )


async def _send_profile(target, db: Database, user: dict) -> None:
    fresh = await db.get_user(int(user["id"])) or user
    used = await db.usage_today(int(user["id"]))
    text = profile_text(fresh, used, await db.free_limit())
    if isinstance(target, CallbackQuery):
        await safe_edit(target, text, back_menu())
    else:
        await target.answer(text, reply_markup=back_menu())


@router.message(Command("profile"))
async def cmd_profile(message: Message, db: Database, user: dict) -> None:
    await _send_profile(message, db, user)


@router.message(Command("sub"))
async def cmd_sub(message: Message, db: Database, user: dict) -> None:
    await message.answer(
        sub_text(user, await db.free_limit(), await db.mega_limit()),
        reply_markup=back_menu(),
    )


@router.callback_query(F.data == "menu:home")
async def cb_menu_home(call: CallbackQuery, state: FSMContext, db: Database) -> None:
    await state.clear()
    await call.answer()
    is_admin = call.from_user.id in settings.admin_ids
    name = call.from_user.first_name or "друг"
    await safe_edit(call, start_text(name), main_menu(is_admin))


@router.callback_query(F.data == "menu:profile")
async def cb_menu_profile(call: CallbackQuery, db: Database, user: dict) -> None:
    await call.answer()
    await _send_profile(call, db, user)


@router.callback_query(F.data == "menu:sub")
async def cb_menu_sub(call: CallbackQuery, state: FSMContext, db: Database, user: dict) -> None:
    await state.clear()
    await call.answer()
    fresh = await db.get_user(int(user["id"])) or user
    await safe_edit(
        call,
        sub_text(fresh, await db.free_limit(), await db.mega_limit()),
        sub_menu(),
    )


@router.callback_query(F.data == "menu:help")
async def cb_menu_help(call: CallbackQuery, db: Database) -> None:
    await call.answer()
    await safe_edit(call, help_text(await db.free_limit()), back_menu())


@router.callback_query(F.data.in_({"menu:free", "menu:mega"}))
async def cb_menu_plans(call: CallbackQuery, db: Database, user: dict) -> None:
    await call.answer()
    await safe_edit(
        call,
        sub_text(user, await db.free_limit(), await db.mega_limit()),
        sub_menu(),
    )


@router.message(StateFilter(None), F.photo | F.document)
async def on_task_media(
    message: Message,
    bot: Bot,
    db: Database,
    user: dict,
    album: list[Message] | None = None,
) -> None:
    messages = album or [message]
    images: list[bytes] = []
    for item in messages[: settings.max_images]:
        file_id: str | None = None
        if item.photo:
            file_id = item.photo[-1].file_id
        elif item.document:
            doc = item.document
            if not (doc.mime_type or "").lower().startswith("image/"):
                continue
            if doc.file_size and doc.file_size > 15 * 1024 * 1024:
                continue
            file_id = doc.file_id
        if not file_id:
            continue
        try:
            buf = BytesIO()
            await bot.download(file_id, destination=buf)
            images.append(prepare_image(buf.getvalue()))
        except ValueError:
            log.warning("unsupported image from user %s", user["id"])
        except Exception:
            log.exception("failed to download image from user %s", user["id"])

    if not images:
        await message.answer(
            "😕 Не смог открыть файл. Пришли задание как <b>фото</b> или скриншот "
            "(JPG, PNG, HEIC). PDF пока не поддерживается."
        )
        return

    note = ""
    for item in messages:
        if item.caption:
            note = item.caption.strip()
            break

    await _handle_task(message, bot, db, user, images=images, note=note, kind="photo")


@router.message(StateFilter(None), F.text & ~F.text.startswith("/"))
async def on_task_text(message: Message, bot: Bot, db: Database, user: dict) -> None:
    text = (message.text or "").strip()
    if len(text) < 3:
        await message.answer("Пришли фото задания или напиши условие текстом.")
        return
    await _handle_task(message, bot, db, user, images=[], note=text, kind="text")


@router.callback_query(F.data.startswith("adm:"))
async def cb_admin_denied(call: CallbackQuery) -> None:
    await call.answer("⛔️ Это админ-панель. Нет доступа.", show_alert=True)


@router.message()
async def on_other(message: Message) -> None:
    await message.answer(
        "Не понял 🤔 Пришли фото задания или текст условия — и я решу."
    )
