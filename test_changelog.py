import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from aiogram.types import Message
from bot.changelog import ReleaseNotice, changelog


class TestNotices(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.notice = ReleaseNotice()
        self.msg = Mock(spec=Message, text="/start", chat=SimpleNamespace(type="private", id=1))
        self.msg.answer = AsyncMock()
        self.handler = AsyncMock()

    async def send(self):
        await self.notice(self.handler, self.msg, {})

    async def test_once_per_restart(self):
        await asyncio.gather(self.send(), self.send())
        self.msg.answer.assert_awaited_once_with(changelog(latest=True), disable_notification=True)
        self.notice = ReleaseNotice()
        await self.send()
        self.assertEqual(self.msg.answer.await_count, 2)
        self.assertEqual(self.handler.await_count, 3)

    async def test_manual_and_admin(self):
        self.msg.text = "/changelog@Bot"
        await self.send()
        self.msg.text = "Привет"
        await self.send()
        self.notice.seen.add(2)
        self.msg.chat.id = 2
        await self.send()
        self.msg.chat.type = "group"
        self.msg.chat.id = 3
        await self.send()
        self.msg.answer.assert_not_awaited()

    async def test_failure_does_not_block(self):
        self.msg.answer.side_effect = [RuntimeError(), None]
        with self.assertLogs("bot.changelog", level="WARNING"):
            await self.send()
        await self.send()
        self.assertEqual(self.msg.answer.await_count, 2)
        self.assertEqual(self.handler.await_count, 2)
