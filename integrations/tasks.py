"""Celery-taken van de verzendkoppeling (docs/features/verzendkoppeling.md).

Twee taken met elk één externe call (binnen de soft-limit van 45 s, een call kan
30 s duren): eerst de zending maken, dan het label ophalen. Tijdelijke fouten
worden opnieuw geprobeerd; een blijvende fout zet de zending op ``fout`` met de
reden voor de bakker.
"""

from __future__ import annotations

from celery import shared_task
from celery.app.task import Task
from django.core.files.base import ContentFile
from django.db import OperationalError, transaction
from django.utils import timezone

from integrations.models import Zending
from integrations.services.zending_label import zending_aanvraag
from integrations.vervoerders.base import (
    FOUT,
    LABEL_GEMAAKT,
    VervoerderFout,
    VervoerderTijdelijkeFout,
    status_rang,
)
from integrations.vervoerders.registry import adapter_voor
from orders.services.invoice_pdf_naming import make_pdf_filename

_RETRY = {
    "autoretry_for": (VervoerderTijdelijkeFout,),
    "retry_backoff": True,
    "retry_backoff_max": 300,
    "retry_jitter": True,
    "max_retries": 3,
}


def _zet_fout(zending: Zending, exc: Exception) -> None:
    zending.status = FOUT
    zending.fout_melding = str(exc)[:500]
    zending.save(update_fields=["status", "fout_melding", "updated_at"])


_GEEN_ANTWOORD = "De vervoerder reageerde niet. Probeer het later opnieuw."


def _laatste_poging(task: Task) -> bool:
    """Na de laatste herhaling geen stille hang: de zending gaat op ``fout``, opnieuw kan."""
    return bool(task.request.retries >= task.max_retries)


@shared_task(bind=True, name="integrations.tasks.maak_zending_taak", **_RETRY)  # type: ignore[untyped-decorator]
def maak_zending_taak(self: Task, tenant_id: int, zending_id: int) -> None:
    """Maak de zending bij de vervoerder (idempotent per referentie) en haal daarna het label."""
    # audit: geen gebruikersactie - systeemwerk; het aanvragen is al gelogd
    with transaction.atomic():
        zending = (
            Zending.objects.select_for_update()
            .select_related("order__customer", "koppeling")
            .filter(pk=zending_id, tenant_id=tenant_id)
            .first()
        )
        if zending is None or zending.status == FOUT:
            return
        if not zending.extern_id and _herroeping_blokkeert(zending):
            return
        if not zending.extern_id:
            aanvraag = zending_aanvraag(zending)
            try:
                resultaat = adapter_voor(zending.koppeling).maak_zending(aanvraag)
            except VervoerderTijdelijkeFout:
                if _laatste_poging(self):
                    _zet_fout(zending, VervoerderFout(_GEEN_ANTWOORD))
                    return
                raise
            except VervoerderFout as exc:
                _zet_fout(zending, exc)
                return
            zending.extern_id = resultaat.extern_id
            zending.barcode = resultaat.barcode
            zending.track_url = resultaat.track_url
            zending.colli = aanvraag.colli
            zending.save(update_fields=["extern_id", "barcode", "track_url", "colli", "updated_at"])
    haal_label_taak.delay(tenant_id, zending_id)


def _herroeping_blokkeert(zending: Zending) -> bool:
    """Herroeping binnengekomen na het aanvragen, vóór het aanmelden: niet aanmelden.

    Lockt de order zoals het vastleggen van een herroeping, zodat die twee elkaar niet
    kruisen (koude blik 8 okt). De zending gaat op fout met de zin voor de bakker.
    """
    from orders.models import Order
    from orders.services.herroeping import herroeping_weigerreden

    order = (
        Order.objects.select_for_update()
        .filter(pk=zending.order_id, tenant_id=zending.tenant_id)
        .first()
    )
    reden = herroeping_weigerreden(order) if order is not None else None
    if reden:
        _zet_fout(zending, VervoerderFout(reden))
        return True
    return False


@shared_task(bind=True, name="integrations.tasks.haal_label_taak", **_RETRY)  # type: ignore[untyped-decorator]
def haal_label_taak(self: Task, tenant_id: int, zending_id: int) -> None:
    """Haal het A6-label op en sla het kaal op met een onraadbare naam; status ``label_gemaakt``.

    De opmaak (huisstijllabel) gebeurt pas bij het printen, zie ``printbatch_pdf``.
    """
    # audit: geen gebruikersactie - systeemwerk; het aanvragen is al gelogd
    zending = (
        Zending.objects.select_related("order__customer", "koppeling", "tenant")
        .filter(pk=zending_id, tenant_id=tenant_id)
        .first()
    )
    if zending is None or not zending.extern_id or zending.label_pdf:
        return
    try:
        pdf = adapter_voor(zending.koppeling).haal_label(zending.extern_id, colli=zending.colli)
    except VervoerderTijdelijkeFout:
        if _laatste_poging(self):
            _zet_fout(zending, VervoerderFout(_GEEN_ANTWOORD))
            return
        raise
    except VervoerderFout as exc:
        _zet_fout(zending, exc)
        return
    naam = make_pdf_filename(zending.order.order_number or str(zending.order_id), prefix="label")
    zending.label_pdf.save(naam, ContentFile(pdf), save=False)
    if status_rang(zending.status) < status_rang(LABEL_GEMAAKT):
        zending.status = LABEL_GEMAAKT
    zending.laatste_status_at = timezone.now()
    zending.save(update_fields=["label_pdf", "status", "laatste_status_at", "updated_at"])


@shared_task(  # type: ignore[untyped-decorator]
    bind=True,
    name="integrations.tasks.verwerk_vervoerder_webhook",
    autoretry_for=(OperationalError,),
    retry_backoff=True,
    retry_backoff_max=600,
    retry_jitter=True,
    max_retries=5,
)
def verwerk_vervoerder_webhook(
    self: Task, tenant_id: int, koppeling_id: int, gebeurtenis: dict[str, object]
) -> None:
    """Statusupdate van de vervoerder; de logica zit in ``zending_status``."""
    # audit: geen gebruikersactie - webhook van de vervoerder
    from integrations.services.zending_status import verwerk_zendinggebeurtenis

    verwerk_zendinggebeurtenis(
        tenant_id=tenant_id, koppeling_id=koppeling_id, gebeurtenis=gebeurtenis
    )


@shared_task(bind=True, name="integrations.tasks.maak_retourlabel_taak", **_RETRY)  # type: ignore[untyped-decorator]
def maak_retourlabel_taak(self: Task, tenant_id: int, retour_id: int) -> None:
    """Retourzending, label en mail; de logica zit in ``retour_zending``."""
    # audit: geen gebruikersactie - systeemwerk na betaling
    from integrations.services.retour_zending import maak_retourlabel, zet_retourlabel_mislukt

    try:
        maak_retourlabel(tenant_id, retour_id)
    except VervoerderTijdelijkeFout as exc:
        if self.request.retries >= self.max_retries:
            # Geen stille hang: de bakker ziet "Retourlabel mislukt" en kan opnieuw aanvragen.
            zet_retourlabel_mislukt(
                tenant_id, retour_id, str(exc) or "De vervoerder reageerde niet."
            )
            return
        raise
