import unittest
from unittest.mock import AsyncMock, patch

from bot import ai, mesh
from bot.handlers import user
from bot.arithmetic import calculate


class Accuracy(unittest.IsolatedAsyncioTestCase):
    def test_exact(self):
        for question, answer in [("Реши 3(x − 4) = 15", "x = 9"), ("-2x+3=4", "x = -1⁄2"),
                                 ("х-8=1", "х = 9")]:
            result = calculate(question)
            self.assertIn("Проверка", result)
            self.assertTrue(result.endswith(answer))
        for question in ("2(x+1=5", "2x²=8", "0x=0", "2x=3 4"):
            self.assertIsNone(calculate(question))

    async def test_one_pass(self):
        raw = "MESH_SOLUTION\nОтвет: 9"
        with patch.object(ai, "_call_model", AsyncMock(return_value=raw)) as model:
            result = await mesh.recognize([b"img"], solve_photo=True)
            self.assertIn("9", result[0]["solution"])
            model.assert_awaited_once()

    async def test_new_photo(self):
        uid = 778811
        user._remember(uid, "user", "Старая задача")
        self.addCleanup(user._dialog.pop, uid, None)
        db, msg = AsyncMock(), AsyncMock()
        db.get_user.return_value = {"id": uid, "free_left": 20}
        with patch.object(mesh, "recognize", AsyncMock(return_value="NEED_CLARIFICATION Уточни знак")) as read:
            await user._handle_task(msg, AsyncMock(), db, {"id": uid}, kind="photo",
                                    images=[b"new"], note="Проверь")
            self.assertFalse(read.await_args.kwargs["history"])
            db.debit_request.assert_not_awaited()
            msg.answer.return_value.edit_text.assert_awaited_with("Уточни знак")
