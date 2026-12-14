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
            async def send(value):
                await user.cdz_input(SimpleNamespace(text=value, answer=AsyncMock()), state, None, None, {})
            await send("Объём информации")
            state.set_state.assert_awaited_with("mesh_grade")
            state.get_state.return_value = "mesh_grade"
            state.get_data.return_value.update(title="Объём информации")
            await send("12")
            handler.assert_not_awaited()
            await send("7 класс")
            state.set_state.assert_awaited_with("mesh_subject")
            state.get_state.return_value = "mesh_subject"
            state.get_data.return_value.update(school_grade=7)
            await send("инфа")
            self.assertEqual(handler.await_args.kwargs["work"], ("Объём информации", "информатика", 7))
            self.assertEqual(handler.await_args.kwargs["shots"], shots)

    async def test_recognized_title(self):
        from unittest.mock import patch, AsyncMock
        from bot import mesh
        from bot.handlers import user
        raw = '[{"marker":"МЭШ","title":"Дроби. Задания повышенной сложности","grade":"6 класс","question":"1/2 + 1/4"}]'
        state, db, message = AsyncMock(), AsyncMock(), AsyncMock()
        db.get_user.return_value = {"free_left": 100, "balance": 0}
        db.usage_today.return_value = 0
        db.free_limit.return_value = 10
        with patch.object(mesh.ai, "_call_model", AsyncMock(return_value=raw)), \
             patch.object(mesh, "by_title", AsyncMock(return_value=None)) as search, \
             patch.object(mesh.ai, "solve", AsyncMock(return_value="3/4")), \
             patch.object(user, "_send_solution", AsyncMock()) as send:
            await user._handle_task(message, AsyncMock(), db, {"id": 324561}, images=[b"img"],
                                    state=state, kind="photo")
            state.set_state.assert_not_awaited()
            self.assertEqual(search.await_args.args[0], "Дроби. Задания повышенной сложности")
            self.assertIn("Класс: 6 · Сложность: повышенная", send.await_args.args[2])
            self.assertFalse(mesh.title_matches("Дроби", "Дроби. Задания базовой сложности",
                                                search.await_args.kwargs["shots"]))

    def test_estimates_and_album_conflicts(self):
        from bot import mesh
        shots = [{"estimated_grade": 7, "question": "2+2"}, {"title": "Счёт", "question": "2+2"}]
        self.assertIn("примерно 7", mesh.describe(mesh.details(shots)))
        self.assertTrue(mesh.compatible(["2+2"], 6, shots))
        self.assertIsNone(mesh.details([{"grade": 7}, {"grade": 8}]))

    async def test_title_only(self):
        from unittest.mock import patch, AsyncMock
        from bot import mesh
        with patch.object(mesh.ai, "_call_model", AsyncMock(return_value='[{"title":"Дроби","grade":5,"difficulty":"базовая"}]')):
            shots = await mesh.recognize([b"img"])
        self.assertEqual(mesh.details(shots)["title"], "Дроби")
        self.assertTrue(mesh.compatible(["1/2 + 1/4"], 5, shots))

class SearchTests(unittest.IsolatedAsyncioTestCase):
    def test_partial(self):
        from bot.mesh import title_matches
        name = "Информационный объём сообщения. Единицы измерения информации. Задания базовой сложности"
        self.assertTrue(title_matches("Информационный объем сообщения. Единицы измер...", name, []))
        self.assertTrue(title_matches("Информационный обьем сообщения единицы измерения информации", name, []))
        self.assertFalse(title_matches("Информационный объем сообщения. Единицы измерения информации", name, [{"difficulty":"высокая"}]))
        self.assertFalse(title_matches("Уравнения вариант 12","Уравнения вариант 13",[]))

    def test_public_card(self):
        from bot.mesh_browser import select_cards
        row = dict(link="https://uchebnik.mos.ru/material/abc-111",title="",
                   text="ИНФОРМАТИКА\nЗапустить\nТест\n7 класс\nИнформационный\nобъём сообщения\nАвтор\n15.12.26\n20")
        self.assertTrue(select_cards([row], "Информационный объем сообщ", "Информатика", []))
        self.assertFalse(select_cards([row], "Информационный объем сообщ", "Информатика", [{"grade": 9}]))

    async def test_no_false_mesh(self):
        from bot import mesh
        from unittest.mock import patch, AsyncMock
        with patch.object(mesh.ai, "_call_model", AsyncMock(return_value='[{"title":"Тест","question":"2+2"}]')):
            self.assertEqual(await mesh.recognize([b"img"],solve_photo=True), [])

    async def test_timeout(self):
        import asyncio
        from unittest.mock import patch
        from bot import mesh_browser
        async def slow(*args):
            await asyncio.sleep(10)
        with patch.object(mesh_browser, "fetch", slow):
            with self.assertRaises(TimeoutError):
                await mesh_browser.timed_fetch("test","",[],timeout=.01)

    async def test_division(self):
        from bot import ai
        self.assertIn("12 : 3 = 4", await ai.solve([], "12:3"))
        self.assertIn("12 : 3 = 4", await ai.solve([], "12/3"))
        self.assertEqual(ai._clean_html("12 / 3 = 4, ½ + ⅓"), "12 : 3 = 4, ½ + ⅓")

class GradeSearch(unittest.IsolatedAsyncioTestCase):
    async def test_same_title(self):
        import json
        from bot import mesh
        from unittest.mock import patch
        from tempfile import TemporaryDirectory
        from pathlib import Path
        with TemporaryDirectory() as folder, patch.object(mesh, "CATALOG", Path(folder)/"catalog.json"):
            works = [dict(title="Дроби. Задания базовой сложности", subject=sub, grade=g,
                          tasks=[dict(question="Пример", answer=str(i))])
                     for i,(sub,g) in enumerate([("Математика", 6), ("Физика", 7), ("Математика", None), ("Математика", 7)])]
            mesh.CATALOG.write_text(json.dumps(works), encoding="utf8")
            self.assertIn("Ответ</b> — 3", await mesh.by_title("Дроби", "матем", 7))
