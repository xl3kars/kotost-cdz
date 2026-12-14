import unittest
from bot.mesh import lookup


class MeshTest(unittest.TestCase):
    def test_variants(self):
        first = {"question": "2 + 2", "answer": 4}
        a = {"title": "Счёт", "tasks": [first, {"question": "3 < 5", "answer": "Да"}]}
        b = {"title": "Счёт", "tasks": [first, {"question": "3 > 5", "answer": "Нет"}]}
        shot = {"number": 1, "question": "2 + 2"}
        self.assertIn("несколько", lookup([a, b], [shot]))
        self.assertIn("2. 3 &lt; 5", lookup([a, b], [shot, {"question": "3 < 5"}]))
        self.assertIsNone(lookup([a], [dict(shot, number=2)]))
        self.assertIsNone(lookup([a], [dict(shot, total=3)]))
        self.assertIsNone(lookup([a], [dict(shot, question="2 - 2")]))

class BrowserTest(unittest.TestCase):
    def test_extract(self):
        from bot.mesh_browser import extract
        body = "Профиль\nЗадание №1\n661\nПереведите 4 байта в биты.\nЗадание №2\n642\n16 бит в байты."
        self.assertEqual(extract(body), [])
        self.assertEqual(extract(body + "\nЗавершить работу"), ["Переведите 4 байта в биты.", "16 бит в байты."])
        self.assertEqual(extract(body.replace("№2", "№3") + "\nЗавершить работу"), [])

class ScreenTest(unittest.IsolatedAsyncioTestCase):
    async def test_screen(self):
        from unittest.mock import patch, AsyncMock
        from bot import mesh
        from bot.mesh_browser import card_grade
        from bot.handlers import user
        from types import SimpleNamespace
        self.assertEqual(card_grade(["цдз", "7 класс"]), 7)
        with patch.object(mesh.ai, "_call_model", new=AsyncMock(return_value='[{"number":1,"question":"4 байта в биты"}]')):
            shots = await mesh.recognize([b"image"])
        self.assertTrue(mesh.compatible(["4 байта в биты"], 7, shots))
        self.assertFalse(mesh.compatible(["8 байт в биты"], 7, shots))
        state = AsyncMock()
        state.get_state.return_value = "mesh_screen"
        state.get_data.return_value = {"shots": shots}
        with patch.object(user, "_handle_task", new=AsyncMock()) as handler:
            await user.cdz_input(SimpleNamespace(text="Объём информации"), state, None, None, {})
            self.assertEqual(handler.await_args.kwargs["work"], ("Объём информации", ""))
            self.assertEqual(handler.await_args.kwargs["shots"], shots)
