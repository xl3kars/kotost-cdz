"""Read Telegram attachments by file content, preserving PDF page order."""
from io import BytesIO
from threading import Lock
from zipfile import ZipFile

from .images import prepare_image

PDF_LOCK = Lock()  # PDFium calls must be serialized across worker threads.


class FileLimit(ValueError):
    pass


def read_attachment(raw):
    if len(raw) > 15 * 1024**2:
        raise FileLimit("Пришли файл до 15 МБ.")
    if raw.startswith(b"%PDF-"):
        import pypdfium2 as pdf
        images = []
        with PDF_LOCK, pdf.PdfDocument(raw) as document:
            if not 1 <= len(document) <= 10:
                raise FileLimit("Раздели PDF на части по 1–10 страниц.")
            for page in document:
                bitmap = page.render(scale=1700 / max(page.get_size()))
                out = BytesIO()
                bitmap.to_pil().convert("RGB").save(out, "JPEG", quality=88)
                images.append(out.getvalue())
                bitmap.close()
                page.close()
        return "pdf", images, ""
    if raw.startswith(b"PK"):
        from docx import Document
        from docx.table import Table
        with ZipFile(BytesIO(raw)) as archive:
            parts = archive.infolist()
            if "word/document.xml" not in archive.namelist():
                raise ValueError("not docx")
            if len(parts) > 1000 or sum(p.file_size for p in parts) > 32000000:
                raise FileLimit("Слишком большой документ Word. Раздели его на части.")
            pictures = [p for p in parts if p.filename.startswith("word/media/") and not p.is_dir()]
            if len(pictures) > 10:
                raise FileLimit("В Word больше 10 изображений. Раздели файл на части.")
            images = [prepare_image(archive.read(p)) for p in pictures]
        doc = Document(BytesIO(raw))
        lines = []
        for block in doc.iter_inner_content():
            if isinstance(block, Table):
                lines.extend(" | ".join(c.text for c in row.cells) for row in block.rows)
            else:
                lines.append(block.text)
        text = "\n".join(lines).strip()
        if len(text) > 24000:
            raise FileLimit("Раздели документ Word на части до 24 000 символов.")
        if doc.element.xpath(".//m:oMath") or not (text or images):
            raise FileLimit("Сохрани этот документ Word в PDF и пришли его, чтобы сохранить формулы и разметку.")
        return "docx", images, text
    if raw.startswith(bytes.fromhex("D0CF11E0")):
        raise FileLimit("Сохрани старый файл DOC как DOCX или PDF и пришли ещё раз.")
    return "photo", [prepare_image(raw)], ""
