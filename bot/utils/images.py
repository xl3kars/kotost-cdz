from __future__ import annotations

from io import BytesIO

from PIL import Image, ImageOps

try:  # HEIC/HEIF с iPhone — если пакет установлен
    from pillow_heif import register_heif_opener

    register_heif_opener()
except Exception:  # pragma: no cover - пакет опционален
    pass

MAX_SIDE = 1800
JPEG_QUALITY = 85


def prepare_image(raw: bytes) -> bytes:
    """Приводит картинку к JPEG разумного размера. Бросает ValueError."""
    try:
        with Image.open(BytesIO(raw)) as img:
            img = ImageOps.exif_transpose(img)
            if img.mode in ("RGBA", "LA", "P"):
                img = img.convert("RGBA")
                background = Image.new("RGB", img.size, (255, 255, 255))
                background.paste(img, mask=img.split()[-1])
                img = background
            else:
                img = img.convert("RGB")
            img.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
            out = BytesIO()
            img.save(out, format="JPEG", quality=JPEG_QUALITY, optimize=True)
            return out.getvalue()
    except Exception as exc:
        raise ValueError("unsupported image") from exc
