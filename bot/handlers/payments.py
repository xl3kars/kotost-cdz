from __future__ import annotations

import logging

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, LabeledPrice, Message, PreCheckoutQuery

from ..config import settings
from ..db import Database
from ..keyboards import sub_menu
from ..texts import fmt_dt, sub_text

router = Router(name="payments")
log = logging.getLogger(__name__)

# days=None — подписка навсегда.
PLANS: dict[str, dict] = {
    "90": {
        "days": 90,
        "stars": settings.mega_stars_90,
        "title": "Mega на 90 дней",
        "description": "Без дневного лимита на 90 дней. Все предметы и распознавание почерка.",
    },
    "forever": {
        "days": None,
        "stars": settings.mega_stars_forever,
        "title": "Mega навсегда",
        "description": "Без дневного лимита навсегда. Все предметы и распознавание почерка.",
    },
}


def _parse_payload(payload: str | None) -> tuple[str, int] | None:
    parts = (payload or "").split(":")
    if len(parts) != 3 or parts[0] != "mega":
        return None
    plan, uid_raw = parts[1], parts[2]
    if plan not in PLANS or not uid_raw.isdigit():
        return None
    return plan, int(uid_raw)


def _period_text(days: int | None, user: dict | None) -> str:
    if days is None:
        return "навсегда"
    if user is not None:
        return f"до <b>{fmt_dt(user['sub_until'])}</b>"
    return f"на {days} дней"


@router.message(Command("buy"))
async def cmd_buy(message: Message, db: Database, user: dict) -> None:
    await message.answer(
        sub_text(user, await db.free_limit(), await db.mega_limit()),
        reply_markup=sub_menu(),
    )


@router.callback_query(F.data.startswith("pay:"))
async def cb_buy(call: CallbackQuery, bot: Bot) -> None:
    plan = (call.data or "").split(":", 1)[1]
    info = PLANS.get(plan)
    if info is None:
        await call.answer("Неизвестный тариф", show_alert=True)
        return
    await call.answer()
    try:
        await bot.send_invoice(
            chat_id=call.from_user.id,
            title=info["title"],
            description=info["description"],
            payload=f"mega:{plan}:{call.from_user.id}",
            provider_token="",
            currency="XTR",
            prices=[
                LabeledPrice(label=info["title"], amount=int(info["stars"]))
            ],
        )
    except Exception:
        log.exception("failed to create Stars invoice (user=%s)", call.from_user.id)
        if call.message is not None:
            await call.message.answer(
                "😔 Не удалось создать счёт на оплату. Попробуй ещё раз через минуту."
            )


@router.pre_checkout_query()
async def on_pre_checkout(query: PreCheckoutQuery) -> None:
    parsed = _parse_payload(query.invoice_payload)
    if parsed is None:
        await query.answer(ok=False, error_message="Неизвестный тариф.")
        return
    plan, uid = parsed
    info = PLANS[plan]
    if query.from_user.id != uid:
        await query.answer(
            ok=False, error_message="Счёт оформлен для другого пользователя."
        )
        return
    if query.currency != "XTR" or query.total_amount != int(info["stars"]):
        await query.answer(
            ok=False,
            error_message="Сумма счёта изменилась. Создай новый счёт.",
        )
        return
    await query.answer(ok=True)


@router.message(F.successful_payment)
async def on_paid(message: Message, db: Database, bot: Bot) -> None:
    payment = message.successful_payment
    if payment is None or message.from_user is None:  # pragma: no cover - defensive
        return
    parsed = _parse_payload(payment.invoice_payload)
    uid = message.from_user.id
    if parsed is None or parsed[1] != uid:
        log.warning(
            "unexpected payment payload user=%s payload=%r",
            uid,
            payment.invoice_payload,
        )
        await message.answer(
            "✅ Оплата получена, но тариф не распознан. Напиши администратору — "
            "мы всё исправим."
        )
        for admin_id in settings.admin_ids:
            try:
                await bot.send_message(
                    admin_id,
                    f"⚠️ Не удалось определить тариф оплаты.\n"
                    f"Пользователь: <code>{uid}</code>\n"
                    f"Payload: <code>{payment.invoice_payload}</code>\n"
                    f"Charge: <code>{payment.telegram_payment_charge_id}</code>",
                )
            except Exception:
                pass
        return

    plan, _ = parsed
    info = PLANS[plan]
    days = info["days"]
    if payment.currency != "XTR" or payment.total_amount != int(info["stars"]):
        log.warning(
            "payment amount mismatch user=%s plan=%s amount=%s",
            uid,
            plan,
            payment.total_amount,
        )

    is_new, user = await db.apply_payment(
        payment.telegram_payment_charge_id,
        uid,
        payment.total_amount,
        "mega",
        days,
    )

    if is_new:
        text = (
            "✅ <b>Оплата получена!</b>\n\n"
            f"💎 <b>Mega {_period_text(days, user)}</b> активирована.\n"
            f"Списано: <b>{payment.total_amount} ⭐</b>\n\n"
            "Теперь можно решать задания без дневного лимита. Спасибо за поддержку!"
        )
    else:
        text = (
            "ℹ️ Этот платёж уже был учтён — подписка активна.\n\n"
            f"💎 <b>Mega {_period_text(days, user)}</b>."
        )
    await message.answer(text, reply_markup=sub_menu())

    for admin_id in settings.admin_ids:
        try:
            await bot.send_message(
                admin_id,
                "⭐ <b>Новая оплата</b>\n\n"
                f"Пользователь: <code>{uid}</code>\n"
                f"Тариф: <b>{info['title']}</b>\n"
                f"Сумма: <b>{payment.total_amount} ⭐</b>\n"
                f"Подписка: {_period_text(days, user)}",
            )
        except Exception:
            pass
