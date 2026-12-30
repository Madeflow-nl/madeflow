"""Beeldverwerking voor product-afbeeldingen.

Geextraheerd uit ``products/models/product.py`` (ADR-0001: het model krimpt,
de servicelaag is de juiste plek voor deze logica). Verzorgt EXIF auto-orient,
center-crop naar vierkant, resize en conversie naar WebP.

Niveau 0 (auto-orient): ``ImageOps.exif_transpose()`` zet foto's automatisch
rechtop op basis van de EXIF-orientatie-flag van het bron-apparaat, voordat de
bestaande crop/resize draait. Zie ``docs/features/foto-rotatie.md``.
"""

from __future__ import annotations

import io
import os

from django.core.files.base import ContentFile
from django.db import models
from PIL import Image, ImageOps

WEBP_QUALITY = 85

# EXIF-tag 0x0112 (274) = Orientation. Waarde 1 (of afwezig) betekent "rechtop";
# 2 t/m 8 zijn flips/rotaties die ``exif_transpose`` in pixels omzet.
EXIF_ORIENTATION_TAG = 0x0112


def _has_orientation(img: Image.Image) -> bool:
    """True als de afbeelding een niet-triviale EXIF-orientatie-flag draagt."""
    return img.getexif().get(EXIF_ORIENTATION_TAG, 1) not in (1, None)


def needs_processing(field: models.fields.files.FieldFile, max_size: tuple[int, int]) -> bool:
    """Bepaal of een afbeeldingsveld verwerkt moet worden.

    Verwerking is nodig bij te grote, niet-WebP of niet-vierkante afbeeldingen,
    en ook wanneer er nog een EXIF-orientatie-flag op staat (anders zou een
    al-vierkante WebP met orientatie-tag stilletjes scheef opgeslagen blijven).
    """
    try:
        field.open()
        img = Image.open(field)
        is_oversized = img.width > max_size[0] or img.height > max_size[1]
        is_not_webp = img.format != "WEBP"
        is_not_square = img.width != img.height
        return is_oversized or is_not_webp or is_not_square or _has_orientation(img)
    except (FileNotFoundError, OSError):
        return False
    finally:
        if field and not field.closed:
            field.close()


def _process_image(field: models.fields.files.FieldFile, max_size: tuple[int, int]) -> None:
    """Auto-orient via EXIF, center-crop naar vierkant, resize en sla op als WebP."""
    field.open()
    pil_img: Image.Image = Image.open(field)
    pil_img = ImageOps.exif_transpose(pil_img)
    pil_img = ImageOps.fit(pil_img, max_size, Image.Resampling.LANCZOS)
    pil_img = pil_img.convert("RGB")

    buffer = io.BytesIO()
    pil_img.save(buffer, format="WEBP", quality=WEBP_QUALITY)
    buffer.seek(0)

    field_name_str = field.name or ""
    name = os.path.splitext(os.path.basename(field_name_str))[0]
    new_name = f"{name}.webp"

    field.save(new_name, ContentFile(buffer.read()), save=False)


def process_image_field(instance: models.Model, field_name: str, max_size: tuple[int, int]) -> bool:
    """Verwerk een afbeeldingsveld op een model-instance.

    Returns:
        True als het veld verwerkt is, False als er geen afbeelding was of
        verwerking niet nodig was.
    """
    field = getattr(instance, field_name)
    if not field:
        return False
    if not needs_processing(field, max_size):
        return False
    _process_image(field, max_size)
    return True
