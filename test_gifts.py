import asyncio
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from bot.db import Database, has_mega
from bot.texts import profile_text


class GiftTests(unittest.IsolatedAsyncioTestCase):
    async def test_gift(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = Database(Path(tmp.name) / "gift.db")
        await db.connect()
        self.addAsyncCleanup(db.close)
        async def visit(i):
            return await db.upsert_user(i, None, "A", None)

        await visit(1)
        await visit(2)
        lifetime = await db.grant_mega(1, None)
        paid = await db.grant_mega(2, 20)
        await db.ensure_user(3)
        await db.start_mega_gifts()
        self.assertEqual((await visit(1))["sub_until"], lifetime["sub_until"])
        self.assertEqual(datetime.fromisoformat((await visit(2))["sub_until"]),
                         datetime.fromisoformat(paid["sub_until"]) + timedelta(days=90))
        self.assertFalse(has_mega(await db.get_user(3)))
        account = await visit(3)
        self.assertTrue(has_mega(account))
        self.assertIn("90 дней", profile_text(account, 0, 20))
        await asyncio.gather(*(visit(i) for i in range(4, 65)))
        self.assertTrue(has_mega(await visit(50)))
        self.assertFalse(has_mega(await visit(51)))
        await db.close()
        await db.connect()
        await db.start_mega_gifts()
        self.assertEqual((await visit(3))["sub_until"], account["sub_until"])
        self.assertEqual(len(await db._fetchall("SELECT * FROM mega_gifts")), 50)
