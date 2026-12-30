"""Het huisstijllabel instellen: aan/uit, versiering uploaden, voorbeeld bewaren (PLAN_HUISSTIJLLABEL).

De eisen aan de versiering staan hier één keer (``controleer_versiering``); het formulier roept
ze aan en ``sla_huisstijl_op`` doet het opnieuw vóór het opslaan (fail-closed). De versiering
wordt altijd opnieuw opgeslagen als PNG via Pillow: geen metadata, geen ander formaat, nooit
groter dan A5 op 300 dpi.
"""

from __future__ import annotations

import uuid
from io import BytesIO
from typing import Any

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.http import HttpRequest
from django.utils.translation import gettext as _
from PIL import Image

from core.services.activity_log import log_activity
from integrations.models import LabelHuisstijl
from integrations.models.label_huisstijl import is_png

MAX_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 40_000_000  # tegen een decompressiebom; A5 op 600 dpi is ~35 miljoen
A5_VERHOUDING = 148 / 210
TOLERANTIE = 0.02
DOEL = (1748, 2480)  # A5 op 300 dpi
VOORBEELD_BREEDTE = 600


def controleer_versiering(bestand: Any) -> Image.Image:
    """Geeft de geopende afbeelding, of een ValidationError met de tekst voor de bakker."""
    if getattr(bestand, "size", 0) > MAX_BYTES:
        raise ValidationError(_("Maximaal 5 MB."))
    if not is_png(bestand):
        raise ValidationError(_("Dit is geen PNG."))
    try:
        bestand.seek(0)
        beeld = Image.open(bestand)
        breedte, hoogte = beeld.size
        if breedte * hoogte > MAX_PIXELS:
            raise ValidationError(_("De afbeelding is te groot; maximaal 300 dpi op A5."))
        beeld.load()
    except ValidationError:
        raise
    except Exception:
        raise ValidationError(_("Dit is geen PNG.")) from None
    if hoogte <= breedte or abs(breedte / hoogte - A5_VERHOUDING) > TOLERANTIE * A5_VERHOUDING:
        raise ValidationError(_("De afbeelding moet staand A5 zijn (verhouding 148 x 210)."))
    return beeld


def _als_png(beeld: Image.Image) -> bytes:
    beeld = beeld.convert("RGBA")
    beeld.thumbnail(DOEL)
    uit = BytesIO()
    beeld.save(uit, format="PNG", optimize=True)
    return uit.getvalue()


def huisstijl_van_tenant(tenant: Any) -> LabelHuisstijl:
    huisstijl, _nieuw = LabelHuisstijl.objects.get_or_create(tenant=tenant)
    return huisstijl


@transaction.atomic
def sla_huisstijl_op(
    *,
    tenant: Any,
    actor: Any,
    aan: bool,
    versiering: Any = None,
    verwijderen: bool = False,
    request: HttpRequest | None = None,
) -> LabelHuisstijl:
    """Zet de instelling, vervangt of verwijdert de versiering en ververst het voorbeeld."""
    png = _als_png(controleer_versiering(versiering)) if versiering else None
    huisstijl = huisstijl_van_tenant(tenant)
    wijzigingen: dict[str, Any] = {}
    if huisstijl.aan != aan:
        wijzigingen["aan"] = [huisstijl.aan, aan]
        huisstijl.aan = aan
    if png is not None or verwijderen:
        if huisstijl.versiering:
            huisstijl.versiering.delete(save=False)
        wijzigingen["versiering"] = "nieuw" if png is not None else "verwijderd"
    if png is not None:
        huisstijl.versiering.save(
            f"versiering-{uuid.uuid4().hex}.png", ContentFile(png), save=False
        )
    _ververs_voorbeeld(huisstijl, png if png is not None else _lees(huisstijl))
    huisstijl.save()
    if wijzigingen:
        log_activity(
            tenant=tenant,
            actor=actor,
            action="huisstijllabel_gewijzigd",
            target_type="label_huisstijl",
            target_id=huisstijl.pk,
            target_label="Huisstijllabel",
            changes=wijzigingen,
            request=request,
        )
    return huisstijl


def _lees(huisstijl: LabelHuisstijl) -> bytes | None:
    if not huisstijl.versiering:
        return None
    try:
        with huisstijl.versiering.open("rb") as bestand:
            return bytes(bestand.read())
    except OSError:
        return None


def _ververs_voorbeeld(huisstijl: LabelHuisstijl, versiering: bytes | None) -> None:
    """Het A5-vel met een verzonnen label, als PNG voor de kaart; één keer per opslaan."""
    import pypdfium2 as pdfium

    from integrations.services.label_huisstijlvel import huisstijlvel
    from integrations.services.label_opmaak import huisstijl_van
    from integrations.services.label_voorbeeld import VOORBEELD_ONTVANGER, voorbeeldlabel

    pdf = huisstijlvel(
        voorbeeldlabel(),
        stijl=huisstijl_van(huisstijl.tenant),
        ontvanger=VOORBEELD_ONTVANGER,
        ordernummer="VOORBEELD",
        versiering=versiering,
        opgemaakt=False,
    )
    pagina = pdfium.PdfDocument(pdf)[0]
    beeld = pagina.render(scale=VOORBEELD_BREEDTE / pagina.get_width()).to_pil()
    uit = BytesIO()
    beeld.save(uit, format="PNG", optimize=True)
    if huisstijl.voorbeeld:
        huisstijl.voorbeeld.delete(save=False)
    huisstijl.voorbeeld.save(
        f"voorbeeld-{uuid.uuid4().hex}.png", ContentFile(uit.getvalue()), save=False
    )
