import unittest
from io import BytesIO
from PIL import Image
from docx import Document
from bot.utils.attachments import read_attachment, FileLimit


class TestFiles(unittest.TestCase):
    def test_pdf_and_photo(self):
        im = Image.new("RGB", (200, 300), "white")
        for fmt, expected in (("PNG", "photo"), ("PDF", "pdf")):
            buf = BytesIO()
            im.save(buf, fmt)
            kind, images, text = read_attachment(buf.getvalue())
            self.assertEqual(kind, expected)
            self.assertEqual(len(images), 1)
            Image.open(BytesIO(images[0])).verify()

    def test_word(self):
        doc = Document()
        doc.add_paragraph("Реши 2 + 2")
        doc.add_table(rows=1, cols=1).cell(0, 0).text = "3 + 3"
        buf = BytesIO()
        doc.save(buf)
        self.assertEqual(read_attachment(buf.getvalue()), ("docx", [], "Реши 2 + 2\n3 + 3"))

    def test_legacy(self):
        with self.assertRaises(FileLimit):
            read_attachment(bytes.fromhex("D0CF11E0"))
