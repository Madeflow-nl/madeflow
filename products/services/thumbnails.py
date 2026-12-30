"""Kleine versies van productfoto's voor de webshop (tegels, mandje, zoeken).

De volle foto (800x800 WebP, zie ``image_processing``) blijft de bron en is wat
het productvenster toont. Daarnaast maakt MadeFlow per foto een kleine versie:
360x360, vierkant uit het midden, WebP kwaliteit 68 (rond 15-25 KB). Een oude,
niet-vierkante foto houdt zijn verhouding (korte zijde 360), zodat de tegel
hetzelfde stuk toont als nu.

Geen extra databaseveld: de naam van de kleine versie volgt uit de naam van de
volle foto. Een nieuwe foto krijgt van de storage altijd een nieuwe naam, dus de
kleine versie ververst vanzelf. Pad, naast de map van de volle foto zodat de
tenant-prefix intact blijft en ``fix_image_paths --clean-orphans`` (dat alleen
``products/images/`` doorloopt) ze niet als wees ziet:

    tenants/1/products/images/brood_ab12.webp
    tenants/1/products/thumbs/brood_ab12-360.webp

Ontbreekt de kleine versie (nog), dan valt de url terug op de volle foto. Zie
``docs/features/snelle-productfotos.md``.
"""

from __future__ import annotations

import io
import logging
import posixpath

from django.core.files.base import ContentFile
from django.core.files.storage import Storage
from django.db.models.fields.files import FieldFile
from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

THUMB_SIZE = 360
THUMB_QUALITY = 68
THUMB_DIR = "thumbs"
IMAGES_DIR = "products/images/"
THUMBS_DIR = f"products/{THUMB_DIR}/"


def thumbnail_name(image_name: str) -> str:
    """Storage-naam van de kleine versie bij de naam van een volle foto.

    Alles na de eerste ``products/images/`` gaat mee onder ``products/thumbs/``,
    zodat ook oude dubbel-geneste paden (``.../images/products/images/x.webp``)
    buiten ``products/images/`` belanden. Zonder die map: naast de fotomap.
    """
    stem = posixpath.splitext(image_name)[0]
    prefix, sep, rest = stem.partition(IMAGES_DIR)
    if sep:
        return f"{prefix}{THUMBS_DIR}{rest}-{THUMB_SIZE}.webp"
    folder, filename = posixpath.split(stem)
    parent = posixpath.dirname(folder)
    return posixpath.join(parent, THUMB_DIR, f"{filename}-{THUMB_SIZE}.webp")


def thumbnail_url_for_name(image_name: str, storage: Storage) -> str:
    """Url van de kleine versie, of van de volle foto als die er (nog) niet is."""
    if not image_name:
        return ""
    small = thumbnail_name(image_name)
    if storage.exists(small):
        return str(storage.url(small))
    return str(storage.url(image_name))


def thumbnail_url(field: FieldFile | None) -> str | None:
    """Url van de kleine versie van een afbeeldingsveld; None zonder foto."""
    if not field:
        return None
    return thumbnail_url_for_name(field.name or "", field.storage)


def is_current(field: FieldFile) -> bool:
    """True als de kleine versie bestaat en niet ouder is dan de volle foto."""
    small = thumbnail_name(field.name or "")
    storage = field.storage
    if not storage.exists(small):
        return False
    try:
        return bool(storage.get_modified_time(small) >= storage.get_modified_time(field.name or ""))
    except (NotImplementedError, OSError):
        return True


def render_thumbnail(source: Image.Image) -> bytes:
    """Maak de WebP-bytes van de kleine versie uit een geopende afbeelding."""
    # audit: geen gebruikersactie - pure beeldbewerking in geheugen
    img = ImageOps.exif_transpose(source)
    if img.width == img.height:
        img = ImageOps.fit(img, (THUMB_SIZE, THUMB_SIZE), Image.Resampling.LANCZOS)
    else:
        # Oude, niet-vierkante foto (van voor de vierkant-uitsnede bij upload):
        # zelfde verhouding houden, anders snijdt de tegel (object-fit: cover)
        # er een ander stuk uit dan de klant nu ziet. Korte zijde 360, nooit groter.
        schaal = min(1.0, THUMB_SIZE / min(img.width, img.height))
        maat = (max(1, round(img.width * schaal)), max(1, round(img.height * schaal)))
        img = img.resize(maat, Image.Resampling.LANCZOS)
    img = img.convert("RGB")
    buffer = io.BytesIO()
    img.save(buffer, format="WEBP", quality=THUMB_QUALITY, method=6)
    return buffer.getvalue()


def ensure_thumbnail(field: FieldFile | None, *, force: bool = False) -> bool:
    """Zorg dat de kleine versie van ``field`` bestaat en actueel is.

    Idempotent: een bestaande, actuele kleine versie blijft staan.

    Returns:
        True als er een kleine versie is (over)geschreven.
    """
    # audit: geen gebruikersactie - afgeleid bestand; de foto-upload zelf is de actie
    if not field or not field.name:
        return False
    small = thumbnail_name(field.name)
    if not force and is_current(field):
        return False
    storage = field.storage
    with storage.open(field.name, "rb") as handle, Image.open(handle) as source:
        data = render_thumbnail(source)
    if storage.exists(small):
        storage.delete(small)
    saved = storage.save(small, ContentFile(data))
    if saved != small:  # pragma: no cover - alleen bij een race tussen twee saves
        logger.warning("thumbnail_naam_afwijkend", extra={"verwacht": small, "kreeg": saved})
    return True


def ensure_thumbnail_safely(field: FieldFile | None) -> bool:
    """Als ``ensure_thumbnail``, maar een kapotte of ontbrekende foto breekt niets.

    Voor het opslaan van een product: de kleine versie is een versnelling, geen
    voorwaarde. Mislukt hij, dan valt de url terug op de volle foto.
    """
    try:
        return ensure_thumbnail(field)
    except (OSError, ValueError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        logger.warning(
            "thumbnail_mislukt",
            extra={"bestand": getattr(field, "name", "")},
            exc_info=True,
        )
        return False
