import asyncio
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from bot.db import Database, has_mega
from bot.handlers import payments, user
from bot.texts import profile_text


class WalletTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Database(Path(tmp.name) / "wallet.db")
        await self.db.connect()
        self.addAsyncCleanup(self.db.close)
        self.uid = 61420631
        self.account = await self.db.upsert_user(self.uid, None, "<Тест>", None)
        user._last_request.pop(self.uid, None)

    async def totals(self, free, paid):
        row = await self.db.get_user(self.uid)
        self.assertEqual((row["free_left"], row["balance"]), (free, paid))

    async def test_gift_paid_and_restart(self):
        await self.totals(20, 0)
        self.assertIn("&lt;Тест&gt;", profile_text(self.account, 0, 0))
        for i in range(20):
            self.assertTrue(await self.db.debit_request(self.uid, 99, i))
        await self.totals(0, 0)
        self.assertFalse(await self.db.debit_request(self.uid, 99, 101))
        self.assertTrue(await self.db.top_up("charge-a", self.uid, 50, 100))
        self.assertFalse(await self.db.top_up("charge-a", self.uid, 50, 100))
        self.assertFalse(await self.db.debit_request(self.uid, 99, 101))
        self.assertTrue(await self.db.debit_request(self.uid, 99, 101, approved=True))
        self.assertFalse(await self.db.debit_request(self.uid, 99, 101))
        await self.db.upsert_user(self.uid, None, "Новое имя", None)
        await self.totals(0, 99)
        snap = await self.db.backup_bytes()
        await self.db.close()
        self.db.path.write_bytes(snap)
        await self.db.connect()
        await self.totals(0, 99)
        self.assertTrue(await self.db.top_up("charge-b", self.uid, 100, 300))
        await self.totals(0, 399)

    async def test_extra_is_optional_and_single_use(self):
        for i in range(20):
            await self.db.debit_request(self.uid, 99, i)
        await self.db.top_up("paid", self.uid, 50, 100)
        msg, call = AsyncMock(), AsyncMock()
        msg.chat.id, msg.message_id = 11, 80
        call.message.chat.id = 11
        call.from_user.id = self.uid
        call.data = f"extra:yes:{self.uid}"
        with patch.object(user.ai, "solve", AsyncMock(return_value="4")), patch.object(user, "_send_solution", AsyncMock()) as send:
            await user._handle_task(msg, AsyncMock(), self.db, self.account, note="2+2")
            send.assert_not_awaited()
            await self.totals(0, 100)
            await user.choose_extra(call, await self.db.get_user(self.uid))
            await user._handle_task(msg, AsyncMock(), self.db, self.account, note="2+2")
            await self.totals(0, 99)
            user._last_request.pop(self.uid, None)
            msg.message_id = 81
            await user._handle_task(msg, AsyncMock(), self.db, self.account, note="3+3")
            send.assert_awaited_once()
            await self.totals(0, 99)

    async def test_midnight(self):
        await self.db.top_up("paid", self.uid, 50, 100)
        for i in range(20):
            await self.db.debit_request(self.uid, 99, i)
        await self.totals(0, 100)
        with patch("bot.db.day_start_iso", return_value="2099-01-01"):
            await self.totals(20, 100)

    async def test_parallel(self):
        await asyncio.gather(*(self.db.top_up("same", self.uid, 100, 300) for i in range(6)))
        await asyncio.gather(*(self.db.debit_request(self.uid, 1, 1) for i in range(6)))
        await self.totals(19, 300)
        with self.assertRaises(ValueError):
            await self.db.top_up("invalid", self.uid, 150, 300)

    async def test_invoice_and_receipt(self):
        for amount, stars in ((100, 50), (300, 100)):
            call = AsyncMock()
            call.data = f"invoice:wallet{amount}"
            call.from_user.id = self.uid
            bot = AsyncMock()
            await payments.cb_buy(call, bot)
            invoice = bot.send_invoice.await_args.kwargs
            self.assertEqual(invoice["prices"][0].amount, stars)
            self.assertEqual(invoice["currency"], "XTR")
            q = AsyncMock()
            q.from_user.id = self.uid
            q.invoice_payload = invoice["payload"]
            q.currency = "XTR"
            q.total_amount = stars
            await payments.on_pre_checkout(q)
            q.answer.assert_awaited_once_with(ok=True)
            q.total_amount += 1
            await payments.on_pre_checkout(q)
            self.assertFalse(q.answer.await_args.kwargs["ok"])
            q.total_amount = stars
            q.from_user.id = self.uid + 1
            await payments.on_pre_checkout(q)
            self.assertFalse(q.answer.await_args.kwargs["ok"])
            q.telegram_payment_charge_id = f"star-{amount}"
            msg = AsyncMock()
            msg.from_user.id = self.uid
            msg.successful_payment = q
            with patch.object(payments.backup, "enabled", return_value=False):
                await payments.on_paid(msg, self.db, bot)
                await payments.on_paid(msg, self.db, bot)
        await self.totals(20, 400)

    async def test_delivery(self):
        msg = AsyncMock()
        msg.chat.id, msg.message_id = 11, 22
        async def run():
            await user._handle_task(msg, AsyncMock(), self.db, self.account, note="2+2")
        with patch.object(user.ai, "solve", AsyncMock(return_value="4")), \
             patch.object(user, "_send_solution", AsyncMock()) as send:
            send.side_effect = RuntimeError("offline")
            with self.assertRaises(RuntimeError):
                await run()
            await self.totals(20, 0)
            send.side_effect = None
            await run()
            await self.totals(19, 0)
            user._last_request.pop(self.uid, None)
            for i in range(19):
                await self.db.debit_request(self.uid, 123, i)
            await run()
            self.assertEqual(send.await_count, 2)
            self.assertIn("0 ₽", msg.answer.await_args.args[0])
            ok, account = await self.db.apply_payment("mega", self.uid, 50, "mega", 90)
            self.assertTrue(ok and has_mega(account))
            msg.message_id += 1
            await run()
            self.assertEqual(send.await_count, 3)
            await self.totals(0, 0)

    async def test_existing_user(self):
        await self.db.close()
        with sqlite3.connect(self.db.path) as conn:
            conn.executescript("DROP TABLE wallets; DROP TRIGGER init_wallet; UPDATE users SET solves_total=500;")
        conn.close()
        await self.db.connect()
        await self.totals(20, 0)
        self.assertEqual((await self.db.get_user(self.uid))["solves_total"], 500)
