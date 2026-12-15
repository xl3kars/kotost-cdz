import unittest
from unittest.mock import AsyncMock, patch

from bot import ai
from bot.conversation import small_talk
from bot.handlers import user


class ConversationTests(unittest.IsolatedAsyncioTestCase):
    async def test_greetings_skip_billing_and_image(self):
        message, db = AsyncMock(), AsyncMock()
        with patch.object(user, "_handle_task", AsyncMock()) as task:
            for text in ("привет", "Привет, как дела?", "Что делаешь?", "Привет, как дела, что делаешь?", "Чё делаешь бро?", "Как у тебя дела?", "👋", "ку",
                         "ПРИВЕТ!!! 😺", "Доброе утро!", "Спасибо большое", "пока"):
                message.text = text
                message.answer.reset_mock()
                await user.on_task_text(message, AsyncMock(), db, {"id": 321, "free_left": 0})
                message.answer.assert_awaited_once()
                self.assertNotIn("Решение", message.answer.await_args.args[0])
            task.assert_not_called()
        message.answer_photo.assert_not_called()
        db.debit_request.assert_not_called()

    async def test_mixed_requests(self):
        for text in ("Привет, реши 2 + 2", "Привет, нарисуй кота", "Спасибо, объясни второй шаг",
                     "как дела у героя рассказа?", "переведи привет", "Привет 2/3", "7 класс"):
            self.assertIsNone(small_talk(text))
        message = AsyncMock()
        message.text = "Привет, реши 2 + 2"
        with patch.object(user, "_handle_task", AsyncMock()) as task:
            await user.on_task_text(message, AsyncMock(), AsyncMock(), {"id": 321})
            self.assertEqual(task.await_args.kwargs["note"], message.text)

    async def test_model_chat(self):
        msg, db = AsyncMock(), AsyncMock()
        msg.text = "Как проходит твой день?"
        db.get_user.return_value = {"id": 321, "free_left": 100}
        with patch.object(ai, "_call_model", AsyncMock(return_value="CHAT_ONLY\nХорошо! А твой?")) as model, \
             patch.object(user, "_send_solution", AsyncMock()) as render:
            await user.on_task_text(msg, AsyncMock(), db, db.get_user.return_value)
            model.assert_awaited_once()
            self.assertEqual(model.await_args.kwargs["mode"], "message")
            msg.answer.return_value.edit_text.assert_awaited_once_with("Хорошо! А твой?", parse_mode=None)
            render.assert_not_called()
            db.debit_request.assert_not_called()

    async def test_chat_after_cdz_help(self):
        msg, state = AsyncMock(), AsyncMock()
        msg.text = "Привет!"
        await user.cdz_start(msg, state)
        msg.answer.reset_mock()
        await user.on_task_text(msg, AsyncMock(), AsyncMock(), {})
        msg.answer.assert_awaited_once()
        state.clear.assert_awaited_once()
        state.update_data.assert_not_called()

    async def test_examples_after_hello(self):
        note = "привет, дай мне примеров для 7 класса одночлен"
        intro = "Привет! С удовольствием помогу, держи несколько понятных примеров одночленов для 7 класса."
        with patch.object(ai, "_call_model", AsyncMock(side_effect=[
            "CHAT_ONLY\n"+intro, "1) 3x\n2) −5ab\n3) 2y²"
        ])) as model:
            result = await ai.solve([], note, allow_chat=True)
            self.assertIn("−5ab", result)
            self.assertNotIsInstance(result, ai.ChatReply)
            self.assertEqual(model.await_count, 2)
            self.assertNotEqual(model.await_args.kwargs["mode"], "message")

    async def test_no_empty_promise(self):
        with patch.object(ai, "_call_model", AsyncMock(return_value="Вот несколько примеров:")):
            with self.assertRaises(ai.AIError):
                await ai.solve([], "Дай примеры по физике", allow_chat=True)
        self.assertFalse(ai._intro_only("Вот примеры: лес, поле, река."))
