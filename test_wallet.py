import asyncio
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from bot.db import Database, has_mega
from bot.handlers import payments, user
from bot.texts import profile_text


class PlanTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Database(Path(tmp.name) / "wallet.db")
        await self.db.connect()
        self.addAsyncCleanup(self.db.close)
        self.uid = 61420631
        self.account = await self.db.upsert_user(self.uid, None, "<Тест>", None)
        user._last_request.pop(self.uid, None)

    async def totals(self, free):
        row = await self.db.get_user(self.uid)
        self.assertEqual(row["free_left"], free)
        self.assertNotIn("balance", row)

    async def test_daily_cap(self):
        for i in range(20):
            self.assertTrue(await self.db.debit_request(self.uid, 99, i))
        self.assertFalse(await self.db.debit_request(self.uid, 99, 21))
        await self.totals(0)
        with patch("bot.db.day_start_iso", return_value="2099-01-01"):
            await self.totals(20)

    async def test_parallel(self):
        await asyncio.gather(*(self.db.debit_request(self.uid, 1, 1) for i in range(6)))
        await self.totals(19)

    async def test_invoices(self):
        self.assertEqual(set(payments.PLANS), {"90", "forever"})
        for plan in payments.PLANS:
            self.assertEqual(payments._parse_payload(f"mega:{plan}:123"), (plan,123))
        for amount in (100,300):
            self.assertIsNone(payments._parse_payload(f"wallet:wallet{amount}:123"))
            call, bot = AsyncMock(), AsyncMock()
            call.data = f"invoice:wallet{amount}"
            await payments.cb_buy(call, bot)
            bot.send_invoice.assert_not_awaited()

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
            await self.totals(20)
            send.side_effect = None
            await run()
            await self.totals(19)
            user._last_request.pop(self.uid, None)
            for i in range(19):
                await self.db.debit_request(self.uid, 123, i)
            await run()
            self.assertEqual(send.await_count, 2)
            self.assertIn("Mega", msg.answer.await_args.args[0])
            ok, account = await self.db.apply_payment("mega", self.uid, 50, "mega", 90)
            self.assertTrue(ok and has_mega(account))
            msg.message_id += 1
            await run()
            self.assertEqual(send.await_count, 3)
            await self.totals(0)

    async def test_existing_user(self):
        await self.db.close()
        with sqlite3.connect(self.db.path) as conn:
            conn.executescript("CREATE TABLE wallets(user_id INTEGER, balance INTEGER); INSERT INTO wallets VALUES(61420631, 100); UPDATE users SET solves_total=500;")
        conn.close()
        await self.db.connect()
        await self.totals(20)
        self.assertEqual((await self.db.get_user(self.uid))["solves_total"], 500)
        with sqlite3.connect(self.db.path) as conn:
            self.assertEqual(conn.execute("SELECT balance FROM wallets").fetchone(), (100,))
        conn.close()
