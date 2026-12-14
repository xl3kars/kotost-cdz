import unittest
from unittest.mock import AsyncMock, patch
from bot.handlers import user


class ResponseSpeedTests(unittest.IsolatedAsyncioTestCase):
    async def run_photo(self, uid, answer):
        message, db = AsyncMock(), AsyncMock()
        db.get_user.return_value = {"free_left": 100, "balance": 0}
        db.usage_today.return_value = 0
        db.free_limit.return_value = 10
        events = []
        message.answer.return_value.edit_text.side_effect = lambda *_: events.append("text")
        message.answer_photo.side_effect = lambda *a, **k: events.append("card")
        with patch.object(user.ai, "_call_model", AsyncMock(return_value="SOLUTION\n" + answer)) as model, \
             patch.object(user.ai, "figure", AsyncMock(side_effect=lambda *a, **k: events.append("figure"))), \
             patch.object(user.draw, "render_solution_pages", return_value=[b"png"]):
            await user._handle_task(message, AsyncMock(), db, {"id": uid}, images=[b"img"],
                                    state=AsyncMock(), kind="photo")
            model.assert_awaited_once()
        message.answer_photo.assert_awaited_once()
        message.answer_document.assert_not_awaited()
        self.caption = message.answer_photo.await_args.kwargs["caption"]
        return events

    async def test_photo_single_request(self):
        self.assertEqual(await self.run_photo(765321, "Ответ: 1/2"), ["card"])
        self.assertIn("½", self.caption)
        self.assertNotIn("─", self.caption)

    async def test_geometry_fallback(self):
        self.assertEqual(await self.run_photo(765322, "Высота треугольника равна 4 см."),
                         ["figure", "card"])

    async def test_geometry_in_one_call(self):
        answer = 'Высота треугольника 4 см.\nDIAGRAM_JSON\n{"points":[{"name":"A","x":0,"y":0},{"name":"B","x":0,"y":4}],"segments":[{"from":"A","to":"B"}]}'
        with patch.object(user.draw, "render_diagram", return_value=b"chart") as render:
            self.assertEqual(await self.run_photo(765323, answer), ["card"])
            render.assert_called_once()
        self.assertNotIn("DIAGRAM_JSON", self.caption)
        self.assertIn("4 см", self.caption)

    async def test_long_solution(self):
        msg, status = AsyncMock(), AsyncMock()
        text = "Шаг вычисления. " * 100 + "\nОтвет: 42"
        with patch.object(user.draw, "render_solution_pages", return_value=[b"png"]):
            await user._send_solution(msg, status, text)
        self.assertIn("42", msg.answer_photo.await_args.kwargs["caption"])
        msg.answer.assert_awaited_once_with(text)
        status.edit_text.assert_not_awaited()
