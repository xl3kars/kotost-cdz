import unittest
from unittest.mock import AsyncMock, patch
from bot.handlers import user


class ResponseSpeedTests(unittest.IsolatedAsyncioTestCase):
    async def run_photo(self, uid, answer):
        message, db = AsyncMock(), AsyncMock()
        db.usage_today.return_value = 0
        db.free_limit.return_value = 10
        events = []
        message.answer.return_value.edit_text.side_effect = lambda *_: events.append("text")
        message.answer_photo.side_effect = lambda *_: events.append("card")
        with patch.object(user.ai, "_call_model", AsyncMock(return_value="SOLUTION\n" + answer)) as model, \
             patch.object(user.ai, "figure", AsyncMock(side_effect=lambda *a, **k: events.append("figure"))), \
             patch.object(user.draw, "render_solution_card", return_value=b"png"):
            await user._handle_task(message, AsyncMock(), db, {"id": uid}, images=[b"img"],
                                    state=AsyncMock(), kind="photo")
            model.assert_awaited_once()
        return events

    async def test_photo_single_request(self):
        self.assertEqual(await self.run_photo(765321, "Ответ: 1/2"), ["text", "card"])

    async def test_text_before_geometry(self):
        self.assertEqual(await self.run_photo(765322, "Высота треугольника равна 4 см."),
                         ["text", "figure", "card"])
