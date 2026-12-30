"""Beeldvoorbewerking voor de pakbonlezing: rechtop, staand, op de modelresolutie.

Een iPhone-foto van een pakbon gaat nu als ruwe bytes naar de API: liggend opgeslagen met
een EXIF-rotatievlag die niemand toepast, waarna het model hem zelf terugschaalt. Een dichte
bon van 16 regels komt dan met ongeveer 25 pixels per tekstregel binnen, op z'n kant. Deze
service zet dat recht voordat het beeld verstuurd wordt.

Drie stappen, in deze volgorde:

1. **EXIF-rotatie in pixels omzetten** (``ImageOps.exif_transpose``, hetzelfde middel als de
   product-foto's, zie ``docs/features/foto-rotatie.md``). Dit is de echte fix: het beeld
   staat daarna zoals de fotograaf het zag.
2. **Staand zetten, maar alleen zonder betekenisvolle orientatie-vlag.** Betekenisvol is
   2 t/m 8: dan heeft stap 1 het beeld al gezet en blijft de stand zoals hij is. Een vlag 1
   (of geen vlag) zegt "zoals opgeslagen" en telt hier als "niets bekend", precies zoals
   ``products/services/image_processing.py`` het ook leest. Is het beeld dan liggend, dan is
   het vrijwel zeker een staande bon die zijwaarts is opgeslagen (een pakbon is A4/A5, staand
   papier) en draaien we 90 graden met de klok mee, de stand die EXIF-orientatie 6 ook zou
   hebben opgelegd. Draait dit een écht liggende bon zijwaarts, dan ziet de eval-set dat: de
   richting is een aanname, geen meting.
3. **Schalen naar de modellimiet**, alleen omlaag. Een groter beeld verstuurt alleen bytes die
   het model zelf weggooit; een kleiner beeld oprekken verzint pixels.

Uitvoer is altijd JPEG op kwaliteit 90: tekst op papier, dus geen WebP-artefacten rond de
letters, en ruim onder de 5 MB per beeld die de API toestaat. Het origineel op schijf wordt
nooit aangeraakt: dat blijft het SKAL-bewijsstuk.

Fail-closed: een bestand dat Pillow niet als beeld kan openen levert ``IngestError`` (dezelfde
fout als de recepten-import gebruikt), zodat de caller stopt in plaats van een kapot beeld te
versturen.
"""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from recipes.services.recipe_import.ingest import IngestError

# EXIF-tag 0x0112 = Orientation; 1 of afwezig betekent "rechtop" (zie image_processing.py).
EXIF_ORIENTATION_TAG = 0x0112
JPEG_KWALITEIT = 90
VOORBEWERKT_MEDIA_TYPE = "image/jpeg"


def _open(pad: str | Path, *, max_lange_zijde: int) -> Image.Image:
    """Open het beeld; ``draft`` houdt een 20000 px JPEG uit het geheugen."""
    try:
        img = Image.open(pad)
        img.draft("RGB", (max_lange_zijde, max_lange_zijde))
        img.load()
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ) as exc:
        raise IngestError(f"Kon pakbonfoto niet openen: {type(exc).__name__}") from exc
    return img


def _staand(img: Image.Image, *, had_orientatie: bool) -> Image.Image:
    """Zet een liggend beeld staand (90 graden met de klok mee) als de EXIF niets zei.

    ``had_orientatie`` is alleen waar bij vlag 2 t/m 8; vlag 1 of geen vlag telt als
    "niets bekend" en dan mag deze stap zijn werk doen.
    """
    if had_orientatie or img.width <= img.height:
        return img
    return img.transpose(Image.Transpose.ROTATE_270)


def _schaal(img: Image.Image, *, max_lange_zijde: int) -> Image.Image:
    """Schaal omlaag tot de lange zijde precies de limiet is; nooit omhoog."""
    lange_zijde = max(img.width, img.height)
    if lange_zijde <= max_lange_zijde:
        return img
    factor = max_lange_zijde / lange_zijde
    breedte = max(1, round(img.width * factor))
    hoogte = max(1, round(img.height * factor))
    if img.width >= img.height:
        breedte = max_lange_zijde
    else:
        hoogte = max_lange_zijde
    return img.resize((breedte, hoogte), Image.Resampling.LANCZOS)


def voorbewerk(pad: str | Path, *, max_lange_zijde: int) -> bytes:
    """Lees een pakbonfoto en geef de voorbewerkte JPEG-bytes.

    Waarheids-contract:
    - de uitvoer staat rechtop volgens de EXIF-vlag van het toestel, en draagt die vlag niet
      meer (de rotatie zit in de pixels);
    - de lange zijde is precies ``max_lange_zijde`` als het beeld groter was, en anders
      onveranderd (nooit oprekken);
    - de uitvoer is JPEG (``VOORBEWERKT_MEDIA_TYPE``) op kwaliteit ``JPEG_KWALITEIT``;
    - het bestand op schijf wordt niet gewijzigd;
    - een niet-leesbaar of niet-beeld bestand levert ``IngestError``, nooit halve bytes.
    """
    # audit: geen gebruikersactie - pure beeldbewerking in het geheugen, muteert niets op
    # schijf of in de database (de save() hieronder schrijft naar een BytesIO-buffer).
    with _open(pad, max_lange_zijde=max_lange_zijde) as bron:
        had_orientatie = bron.getexif().get(EXIF_ORIENTATION_TAG, 1) not in (1, None)
        img = ImageOps.exif_transpose(bron) or bron
        img = _staand(img, had_orientatie=had_orientatie)
        img = _schaal(img, max_lange_zijde=max_lange_zijde)
        if img.mode != "RGB":
            img = img.convert("RGB")
        buffer = io.BytesIO()
        # Zonder exif-argument schrijft Pillow geen orientatie-vlag: de stand zit in de pixels.
        img.save(buffer, format="JPEG", quality=JPEG_KWALITEIT)
    return buffer.getvalue()
