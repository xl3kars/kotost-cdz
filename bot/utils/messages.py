from __future__ import annotations

import html
import logging
import re

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery

log = logging.getLogger(__name__)

TAG_RE = re.compile(
    r"</?(?:b|i|u|s|code|pre|a|blockquote|tg-spoiler|sup|sub)[^>]*>", re.I
)


def strip_html(text: str) -> str:
    return html.unescape(TAG_RE.sub("", text or ""))


def split_message(text: str, limit: int = 3900) -> list[str]:
    text = text or ""
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    current = ""
    # Keep multi-row formulas together across Telegram message boundaries.
    blocks = re.sub(r"<pre>[^<]*</pre>", lambda m: m[0].replace("\n", "\x00"), text)
    blocks = re.sub(r"(?m)^\u2060[^\n]*\n[^\n]*─{3,}[^\n]*\n[^\n]+",
                    lambda m: m[0].replace("\n", "\x00"), blocks)
    for line in blocks.split("\n"):
        line = line.replace("\x00", "\n")
        if len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            for i in range(0, len(line), limit):
                chunks.append(line[i : i + limit])
            continue
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit:
            chunks.append(current)
            current = line
        else:
            current = candidate
    if current:
        chunks.append(current)
    return [c for c in chunks if c.strip()] or [text[:limit]]


async def safe_edit(call: CallbackQuery, text: str, markup=None) -> None:
    message = call.message
    if message is None:
        return
    try:
        await message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return
        try:
            await message.answer(text, reply_markup=markup)
        except Exception:  # pragma: no cover
            log.exception("failed to send fallback message")
