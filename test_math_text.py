from io import BytesIO
import unittest
from unittest.mock import AsyncMock, patch

from PIL import Image, ImageDraw, ImageOps

from bot import ai, draw
from bot.handlers import user


class MathTextTests(unittest.TestCase):
    def test_examples(self):
        for text, expected in (
            ("<code>1) ¾ + ⅖</code>", "1) ¾ + ⅖"),
            ("<pre>2) 7/8 − 1/6</pre>", "2) ⅞ − ⅙"),
            ("1) (4⁄9) × (3⁄8)", "1) (⁴⁄₉) × (⅜)"),
            ("2) (5/12) ÷ (10/21)", "2) (⁵⁄₁₂) ÷ (¹⁰⁄₂₁)"),
            ("1/2 + 1/3 = 5/6", "½ + ⅓ = ⅚"),
            ("7/10 − 3/8 = 13/40", "⁷⁄₁₀ − ⅜ = ¹³⁄₄₀"),
            ("<b>Ответ:</b> 1 11/18", "<b>Ответ:</b> 1 ¹¹⁄₁₈"),
        ):
            with self.subTest(text=text):
                self.assertEqual(draw.telegram_fractions(text), expected)
                self.assertEqual(draw.telegram_fractions(expected), expected)

    def test_ordinary_math(self):
        text = "(3.5 + 1.25) × 2.4 − 1.8"
        self.assertEqual(draw.telegram_fractions(f"<code>{text}</code>"), text)
        for literal in ("<pre>print(3/4)</pre>", "https://example.com/1/2", "0.5/2.5", "x²/3"):
            self.assertEqual(draw.telegram_fractions(literal), literal)
        self.assertEqual(draw.stack_fractions("x²/3"), "x²⁄3")

    def test_bars_centered_on_actual_digits(self):
        font = draw._font(48)
        for token in ("1⁄2", "7⁄10", "15⁄8", "(3 + 2)⁄6", "11⁄18"):
            image = Image.new("L", (400, 180), 255)
            width = draw._width(token, font)
            draw._draw_fraction(ImageDraw.Draw(image), token, 20, 90, width, font, 0)
            ink = ImageOps.invert(image)
            boxes = [ink.crop((0, a, 400, b)).getbbox() for a, b in ((0, 85), (85, 95), (95, 180))]
            for left, _, right, _ in boxes:
                self.assertAlmostEqual((left + right) / 2, 20 + width / 2, delta=2.5)
            self.assertGreater(boxes[1][2] - boxes[1][0], max(box[2]-box[0] for box in boxes[::2]))

    def test_grouped_and_nested(self):
        self.assertEqual(draw._fraction_parts("(3 + 2)⁄6"), ("3 + 2", "6"))
        self.assertEqual(draw._fraction_parts("(1⁄2)⁄(3⁄4)"), ("½", "¾"))
        text = ai._clean_html("⅚ + 7/9 = 29/18 = 1 11/18")
        self.assertEqual(draw.stack_fractions(text), "5⁄6 + 7⁄9 = 29⁄18 = 1 11⁄18")

    def test_long_solution(self):
        text = ("<b>Сложение</b>\n1/2 + 1/3 = 5/6\n\n" * 17).strip()
        pages = draw.render_solution_pages(text, title="Дроби")
        self.assertTrue(1 < len(pages) <= 10)
        for page in pages:
            with Image.open(BytesIO(page)) as img:
                self.assertLessEqual(img.height, 1920)
                img.verify()


class TelegramTests(unittest.IsolatedAsyncioTestCase):
    async def test_album(self):
        msg, status = AsyncMock(), AsyncMock()
        with patch.object(draw, "render_solution_pages", return_value=[b"p1", b"p2"]):
            await user._send_solution(msg, status, "1/2 + 1/3 = 5/6")
        album = msg.answer_media_group.await_args.kwargs["media"]
        self.assertEqual([p.caption for p in album], ["½ + ⅓ = ⅚", None])
        status.delete.assert_awaited_once()

    async def test_fallback(self):
        msg, status = AsyncMock(), AsyncMock()
        with patch.object(draw, "render_solution_pages", return_value=[]):
            await user._send_solution(msg, status, "1/2 + 1/3 = 5/6")
        status.edit_text.assert_awaited_once_with("½ + ⅓ = ⅚")
