"""
Shared validators for cross-app reuse.
"""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.db.models.fields.files import FieldFile
from django.utils.translation import gettext


def validate_open_days(value: list[int]) -> None:
    """
    Validate open_days field.

    Rules:
    - Must be a list
    - Each value must be an int between 1-7 (ISO weekday: 1=Monday, 7=Sunday)
    - No duplicates allowed
    - Empty list is valid (means all days)
    """
    if not isinstance(value, list):
        raise ValidationError("open_days must be a list.")

    seen: set[int] = set()
    for day in value:
        if not isinstance(day, int):
            raise ValidationError(f"Each day must be an integer, got {type(day).__name__}.")
        if day < 1 or day > 7:
            raise ValidationError(f"Day must be between 1 and 7 (ISO weekday), got {day}.")
        if day in seen:
            raise ValidationError(f"Duplicate day found: {day}.")
        seen.add(day)


# --- Upload-validatie (B4, #9): controleer werkelijke content, niet de extensie ---
#
# Extensie en Content-Type zijn beide door de client vervalsbaar. We sniffen de
# magic bytes en verifieren afbeeldingen extra met Pillow. SVG wordt hard geweigerd
# (script-drager). Bron-van-waarheid voor alle upload-deuren (serializer-buitendeur)
# en als veld-validator op de FileFields (vangnet voor callers die de buitendeur
# overslaan, bv. ModelForm/admin).

_PNG = b"\x89PNG\r\n\x1a\n"
_JPEG = b"\xff\xd8\xff"
_GIF87 = b"GIF87a"
_GIF89 = b"GIF89a"
_PDF = b"%PDF"
_ZIP = b"PK\x03\x04"  # xlsx (Office Open XML = zip-container)
_OLE2 = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # legacy .xls (OLE2 compound)

IMAGE_KINDS = frozenset({"jpeg", "png", "gif", "webp"})
VIDEO_KINDS = frozenset({"mp4", "webm"})
_EBML = b"\x1a\x45\xdf\xa3"  # Matroska-container; webm als DocType "webm" erin staat
# Merken van een mp4 die browsers afspelen. Niet: "qt  " (QuickTime .mov), "heic", "M4A ".
_MP4_MERKEN = frozenset({b"isom", b"iso2", b"iso5", b"iso6", b"mp41", b"mp42", b"avc1", b"dash"})

# Een welkomstfilmpje van een halve minuut past hier ruim in; groter laadt op de
# telefoon van een bezoeker te traag voor een bolletje dat vanzelf speelt.
MAX_VIDEO_BYTES = 25 * 1024 * 1024
EXCEL_KINDS = frozenset({"xlsx", "xls"})
PDF_KINDS = frozenset({"pdf"})


def _read_head(f: Any, size: int = 512) -> bytes:
    """Lees de eerste ``size`` bytes en zet de filepointer terug op 0."""
    f.seek(0)
    raw = f.read(size)
    f.seek(0)
    # Tekstmodus-fallback (normaal is een upload binair).
    head: bytes = raw.encode("utf-8", "ignore") if isinstance(raw, str) else raw
    return head


def sniff_upload_kind(f: Any) -> str:
    """Bepaal het werkelijke bestandstype op magic bytes (niet op extensie).

    Returns een van: ``jpeg``, ``png``, ``gif``, ``webp``, ``pdf``, ``xlsx``,
    ``xls``, ``mp4``, ``webm``, ``svg`` of ``unknown``.
    """
    head = _read_head(f)
    if head.startswith(_PNG):
        return "png"
    if head.startswith(_JPEG):
        return "jpeg"
    if head.startswith(_GIF87) or head.startswith(_GIF89):
        return "gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head.startswith(_PDF):
        return "pdf"
    if head.startswith(_ZIP):
        return "xlsx"
    if head.startswith(_OLE2):
        return "xls"
    if head[4:8] == b"ftyp" and head[8:12] in _MP4_MERKEN:
        return "mp4"
    if head.startswith(_EBML) and b"webm" in head[:64]:
        return "webm"
    if b"<svg" in head.lower():
        return "svg"
    return "unknown"


def _pillow_verifies(f: Any) -> bool:
    """True als Pillow het bestand als een echte afbeelding kan openen.

    Een afbeelding boven de pixelgrens (``core.apps.MAX_IMAGE_PIXELS``) geeft een
    eigen, begrijpelijke fout in plaats van "bestandstype niet toegestaan".
    """
    from PIL import Image

    f.seek(0)
    try:
        with Image.open(f) as img:
            img.verify()
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ValidationError(
            gettext("Deze foto heeft te veel pixels. Maak hem kleiner en probeer het opnieuw.")
        ) from exc
    except Exception:
        return False
    finally:
        f.seek(0)
    return True


def _validate_upload(f: Any, allowed: frozenset[str]) -> None:
    """Weiger SVG en alles waarvan de magic bytes niet in ``allowed`` zitten.

    Voor afbeeldingen geldt bovenop de magic-byte-match een Pillow-verificatie,
    zodat een bestand met een geldige header maar kapotte/niet-afbeelding-inhoud
    alsnog sneuvelt.
    """
    # Model-veld-vangnet: alleen VERSE uploads valideren. Een reeds opgeslagen
    # FieldFile (committed) opnieuw openen bij full_clean() zou een ontbrekend
    # bestand (bv. feature-server met niet-gesyncte prod-media) laten crashen en
    # een legacy-formaat (BMP/TIFF/ICO uit Django's ruimere historie) onterecht
    # weigeren op een veld dat de gebruiker niet aanraakt. Rauwe upload
    # (serializer-deur) is geen FieldFile en wordt dus wel gevalideerd.
    if isinstance(f, FieldFile) and getattr(f, "_committed", True):
        return
    try:
        kind = sniff_upload_kind(f)
    except OSError as exc:
        # Verse upload die niet leesbaar is: fail-closed weigeren.
        raise ValidationError(gettext("Kon het geuploade bestand niet lezen.")) from exc
    if kind == "svg":
        raise ValidationError(gettext("SVG-bestanden zijn niet toegestaan."))
    if kind not in allowed:
        raise ValidationError(gettext("Bestandstype niet toegestaan."))
    if kind in IMAGE_KINDS and not _pillow_verifies(f):
        raise ValidationError(gettext("Bestandstype niet toegestaan."))


def validate_uploaded_image(f: Any) -> None:
    """Veld-/serializer-validator: accepteer alleen echte afbeeldingen (geen SVG)."""
    _validate_upload(f, IMAGE_KINDS)


def validate_uploaded_video(f: Any) -> None:
    """Veld-/form-validator: alleen mp4 of webm, en niet groter dan ``MAX_VIDEO_BYTES``."""
    if isinstance(f, FieldFile) and getattr(f, "_committed", True):
        return
    naam = str(getattr(f, "name", "") or "").lower()
    if not naam.endswith((".mp4", ".webm")):
        raise ValidationError(gettext("Kies een filmpje in mp4 of webm."))
    if (getattr(f, "size", 0) or 0) > MAX_VIDEO_BYTES:
        mb = MAX_VIDEO_BYTES // (1024 * 1024)
        raise ValidationError(
            gettext("Het filmpje is groter dan %(mb)s MB. Maak het korter of kleiner.") % {"mb": mb}
        )
    _validate_upload(f, VIDEO_KINDS)


def validate_uploaded_thanks_video(f: Any) -> None:
    """Bedankmedia: passende mp4/webm-header of geverifieerde gif, maximaal 10 MB."""
    if isinstance(f, FieldFile) and getattr(f, "_committed", True):
        return
    extension = str(getattr(f, "name", "") or "").rsplit(".", 1)[-1].lower()
    if extension not in {"mp4", "webm", "gif"}:
        raise ValidationError(gettext("Alleen mp4, webm of gif."))
    size = getattr(f, "size", None)
    if size is None or size > 10 * 1024 * 1024:
        raise ValidationError(gettext("Maximaal 10 MB."))
    _validate_upload(f, frozenset({extension}))


# Een recept-pdf gaat als bijlage mee in een mail; Postmark neemt max 10 MB per mail
# en telt de bijlage na base64 (ongeveer 4/3 groter). 7 MB pdf wordt zo ruim 9,3 MB,
# met ruimte voor de mailtekst.
MAX_DOWNLOAD_BYTES = 7 * 1000 * 1000


def validate_download_pdf(f: Any) -> None:
    """Veld-/serializer-validator: alleen een echte pdf, niet groter dan ``MAX_DOWNLOAD_BYTES``."""
    if isinstance(f, FieldFile) and getattr(f, "_committed", True):
        return
    if (getattr(f, "size", 0) or 0) > MAX_DOWNLOAD_BYTES:
        mb = MAX_DOWNLOAD_BYTES // (1000 * 1000)
        raise ValidationError(
            gettext("De pdf is groter dan %(mb)s MB. Maak hem kleiner.") % {"mb": mb}
        )
    _validate_upload(f, PDF_KINDS)


def validate_recipe_upload(f: Any) -> None:
    """Recept-import: Excel, foto of PDF; magic-byte-geverifieerd, geen SVG."""
    _validate_upload(f, IMAGE_KINDS | EXCEL_KINDS | PDF_KINDS)


def validate_pakbon_upload(f: Any) -> None:
    """Pakbon-upload: foto of PDF; magic-byte-geverifieerd, geen SVG."""
    _validate_upload(f, IMAGE_KINDS | PDF_KINDS)
