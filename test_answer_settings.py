import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from bot.db import Database
from bot.handlers import user


class AnswerSettingsTests(unittest.IsolatedAsyncioTestCase):
    async def test_persistent_personal_choice(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Database(Path(folder) / "test.db")
            await db.connect()
            try:
                first = await db.upsert_user(1001, None, "A", None)
                await db.upsert_user(1002, None, "B", None)
                self.assertFalse(first["text_only"])
                call = AsyncMock()
                call.from_user.id = 1001
                call.data = "answers:fast"
                await user.cb_settings(call, first, db)
                keys = call.message.edit_text.await_args.kwargs["reply_markup"].inline_keyboard
                self.assertIn("✓", keys[0][0].text)
                await db.close()
                await db.connect()
                fresh = await db.upsert_user(1001, None, "A", None)
                self.assertTrue(fresh["text_only"])
                self.assertFalse((await db.get_user(1002))["text_only"])
                call.data = "answers:images"
                await user.cb_settings(call, fresh, db)
                self.assertFalse((await db.get_user(1001))["text_only"])
            finally:
                await db.close()

    async def test_fast_geometry_skips_all_images(self):
        msg, db = AsyncMock(), AsyncMock()
        db.get_user.return_value = {"text_only": 1, "free_left": 10, "balance": 0}
        with patch.object(user.ai, "solve", AsyncMock(return_value="Высота треугольника равна 4 см.")) as solve, \
             patch.object(user.ai, "figure", AsyncMock()) as figure, \
             patch.object(user, "_send_solution", AsyncMock()) as card:
            await user._handle_task(msg, AsyncMock(), db, {"id": 871920}, note="Найди высоту треугольника")
            self.assertIsNone(solve.await_args.kwargs["diagram"])
            figure.assert_not_called()
            card.assert_not_called()
            msg.answer.return_value.edit_text.assert_awaited_once()
            db.debit_request.assert_awaited_once()
