"""Foto bij een mededeling klaarmaken voor de mail.

Mailclients (Outlook, oudere Apple Mail) tonen geen WebP, dus anders dan bij
productfoto's wordt hier naar JPEG geschreven. Geen vierkante crop: een sfeer-
of winkelfoto houdt zijn eigen verhouding. EXIF-orientatie wordt eerst in de
pixels gezet (zie ``docs/features/foto-rotatie.md``).
"""

from __future__ import annotations

import os
from io import BytesIO
from typing import TYPE_CHECKING, Any

from django.core.files.base import ContentFile
from PIL import Image, ImageOps

if TYPE_CHECKING:
    from announcements.models import Announcement

# Een mail is maximaal ~600 px breed; 1200 px houdt hem scherp op retina.
ANNOUNCEMENT_IMAGE_MAX_WIDTH = 1200
ANNOUNCEMENT_IMAGE_JPEG_QUALITY = 82


def prepare_announcement_image(upload: Any) -> ContentFile[bytes]:
    """Zet een geuploade foto om naar een mailvriendelijke JPEG.

    Contract: ``upload`` is een al gevalideerde afbeelding (Form-ImageField).
    Resultaat: rechtop gezet, hooguit ``ANNOUNCEMENT_IMAGE_MAX_WIDTH`` breed
    met behoud van verhouding, RGB, JPEG, bestandsnaam ``<stam>.jpg``.
    Raakt geen database; de aanroeper slaat hem op het model op.
    """
    upload.seek(0)
    with Image.open(upload) as source:
        img = ImageOps.exif_transpose(source)
        if img.width > ANNOUNCEMENT_IMAGE_MAX_WIDTH:
            height = round(img.height * ANNOUNCEMENT_IMAGE_MAX_WIDTH / img.width)
            img = img.resize((ANNOUNCEMENT_IMAGE_MAX_WIDTH, height), Image.Resampling.LANCZOS)
        if img.mode in ("RGBA", "LA", "P"):
            # Transparantie op wit leggen; anders wordt het zwart in JPEG.
            rgba = img.convert("RGBA")
            rgb = Image.new("RGB", rgba.size, (255, 255, 255))
            rgb.paste(rgba, mask=rgba.getchannel("A"))
        else:
            rgb = img.convert("RGB")
    buffer = BytesIO()
    rgb.save(buffer, format="JPEG", quality=ANNOUNCEMENT_IMAGE_JPEG_QUALITY, optimize=True)
    stem = os.path.splitext(os.path.basename(getattr(upload, "name", "") or "foto"))[0]
    return ContentFile(buffer.getvalue(), name=f"{stem or 'foto'}.jpg")


def apply_announcement_image(announcement: Announcement, upload: Any, remove: bool) -> None:
    """Zet, vervang of wis de foto van een opgeslagen mededeling.

    Contract: ``upload`` (nieuw bestand) wint van ``remove``. Zonder upload en
    zonder ``remove`` blijft de huidige foto staan. Het oude bestand blijft in
    de storage staan: al verstuurde mails verwijzen er nog naar. Slaat alleen
    het veld ``image`` op.
    """
    if upload is not None:
        prepared = prepare_announcement_image(upload)
        announcement.image.save(prepared.name or "foto.jpg", prepared, save=False)
    elif remove and announcement.image:
        announcement.image = None
    else:
        return
    announcement.save(update_fields=["image", "updated_at"])
