import asyncio
import unittest
from unittest.mock import AsyncMock

from bot.handlers.user import _with_progress


class ProgressTests(unittest.IsolatedAsyncioTestCase):
    async def test_updates_same_message_then_stops(self):
        status = AsyncMock()
        reached = asyncio.Event()

        async def edit(text, **kwargs):
            if text == "second":
                reached.set()

        status.edit_text.side_effect = edit
        result = await asyncio.wait_for(_with_progress(
            status, reached.wait(), [(0, "first"), (0, "second"), (1, "late")]
        ), 1)
        self.assertTrue(result)
        self.assertEqual([x.args[0] for x in status.edit_text.await_args_list], ["first", "second"])

    async def test_fast_answer_and_failure(self):
        status = AsyncMock()
        self.assertEqual(await _with_progress(status, AsyncMock(return_value=42)()), 42)
        with self.assertRaises(ValueError):
            await _with_progress(status, AsyncMock(side_effect=ValueError)())
        status.edit_text.assert_not_called()

    async def test_edit_error_does_not_cancel_solution(self):
        status = AsyncMock()
        attempted = asyncio.Event()

        async def edit(*args, **kwargs):
            attempted.set()
            raise RuntimeError()

        status.edit_text.side_effect = edit
        self.assertTrue(await asyncio.wait_for(
            _with_progress(status, attempted.wait(), [(0, "first")]), 1))
