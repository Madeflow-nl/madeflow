"""Lokale demo-beelden zonder fixture, tekst, font of netwerkbron."""

from __future__ import annotations

from io import BytesIO

from django.core.files.base import ContentFile
from PIL import Image, ImageDraw


def synthetic_image(name: str, size: tuple[int, int]) -> ContentFile[bytes]:
    """Maak herkenbare geometrische placeholderbytes; fouten blijven zichtbaar."""
    width, height = size
    image = Image.new("RGB", size, "#f4e9db")
    draw = ImageDraw.Draw(image)
    draw.ellipse((width // 4, height // 4, width * 3 // 4, height * 3 // 4), fill="#b45309")
    draw.line(
        (width // 3, height * 2 // 3, width * 2 // 3, height // 3),
        fill="#ffffff",
        width=max(1, width // 25),
    )
    buffer = BytesIO()
    image.save(buffer, format="WEBP", quality=85)
    return ContentFile(buffer.getvalue(), name=f"synthetic-{name}.webp")
