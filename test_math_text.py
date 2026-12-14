import unittest

from bot.draw import telegram_fractions
from bot.utils.messages import split_message


class MathTextTests(unittest.TestCase):
    def test_examples(self):
        for text, center, top, bottom in (
            ("<code>1) ¾ + ⅖</code>", "1) ─── + ───", "32", "45"),
            ("<pre>2) 7/8 − 1/6</pre>", "2) ─── − ───", "71", "86"),
            ("1) (4⁄9) × (3⁄8)", "1) (───) × (───)", "43", "98"),
            ("2) (5/12) ÷ (10/21)", "2) (───) ÷ (───)", "510", "1221"),
        ):
            lines = telegram_fractions(text).splitlines()
            self.assertEqual(lines[1], center)
            self.assertEqual("".join(lines[0].replace("\u2060","").split()), top)
            self.assertEqual("".join(lines[2].split()), bottom)

    def test_ordinary_math(self):
        text = "(3.5 + 1.25) × 2.4 − 1.8"
        self.assertEqual(telegram_fractions(f"<code>{text}</code>"), text)
        program = "<pre>print(3/4)</pre>"
        self.assertEqual(telegram_fractions(program), program)

    def test_split(self):
        block = telegram_fractions("1/2 + 3/4")
        self.assertEqual(split_message("a"*36 + "\n" + block, 40), ["a"*36, block])
