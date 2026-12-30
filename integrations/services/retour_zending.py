"""Retourzending en -label bij de vervoerder (docs/features/retour.md).

Na betaling (of gratis met code) staat de retour op ``betaald``. Deze service maakt
dan in stappen, elk idempotent: de retour-``Zending`` (parent = de heen-zending),
de retour bij de vervoerder, het A6-label, en tot slot status ``label_verstuurd``
plus de mail met het label. Fail-closed: geen heen-zending of geen koppeling = stoppen
met een logregel, nooit een label zonder parent.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from core.logging import get_logger
from core.services.activity_log import log_activity
from integrations.models import Zending
from integrations.services.label_opmaak import retourvel_voor
from integrations.vervoerders.base import (
    AANGEVRAAGD,
    FOUT,
    LABEL_GEMAAKT,
    RetourAanvraag,
    VervoerderFout,
    VervoerderTijdelijkeFout,
)
from integrations.vervoerders.registry import adapter_voor
from orders.models import Retour, RetourStatus
from orders.services.invoice_pdf_naming import make_pdf_filename

logger = get_logger(__name__)


def _retour_zending(retour: Retour) -> Zending | None:
    """De retour-``Zending`` (maakt hem één keer); ``None`` zonder heen-zending."""
    with transaction.atomic():
        retour = Retour.objects.for_tenant(retour.tenant).select_for_update().get(pk=retour.pk)
        if retour.zending_id:
            return retour.zending
        heen = (
            Zending.objects.for_tenant(retour.tenant)
            .filter(order=retour.order, richting="heen")
            .exclude(extern_id="")
            .select_related("koppeling")
            .first()
        )
        if heen is None:
            return None
        zending = Zending.objects.create(
            tenant=retour.tenant,
            order=retour.order,
            koppeling=heen.koppeling,
            richting="retour",
            soort="pakket",
            referentie=f"{retour.order.order_number or retour.order_id}-R{retour.pk}",
            status=AANGEVRAAGD,
        )
        retour.zending = zending
        retour.save(update_fields=["zending"])
        return zending


def _parent_id(retour: Retour) -> str:
    heen = Zending.objects.for_tenant(retour.tenant).get(order=retour.order, richting="heen")
    return str(heen.extern_id)


def _vraag_retour_aan(retour: Retour, zending: Zending) -> bool:
    """Retour bij de vervoerder plus label; ``False`` bij een blijvende fout."""
    klant = retour.order.customer
    try:
        # Binnen de try: een uitgezette of ontkoppelde vervoerder is een blijvende fout die de
        # bakker ziet, geen crash van de taak.
        adapter = adapter_voor(zending.koppeling)
        # Row-lock op de zending (zelfde patroon als maak_zending_taak): twee taken tegelijk,
        # bijvoorbeeld na "Label opnieuw aanvragen", maken nooit twee retourzendingen.
        with transaction.atomic():
            zending = Zending.objects.select_for_update().get(
                pk=zending.pk, tenant_id=retour.tenant_id
            )
            if not zending.extern_id:
                resultaat = adapter.maak_retour(
                    RetourAanvraag(
                        parent_extern_id=_parent_id(retour),
                        naam=klant.name,
                        email=klant.email or "",
                        referentie=zending.referentie,
                    )
                )
                zending.extern_id = resultaat.extern_id
                zending.barcode = resultaat.barcode
                zending.track_url = resultaat.track_url
                zending.status = AANGEVRAAGD
                zending.fout_melding = ""
                zending.save(
                    update_fields=[
                        "extern_id",
                        "barcode",
                        "track_url",
                        "status",
                        "fout_melding",
                        "updated_at",
                    ]
                )
        if not zending.label_pdf:
            pdf = retourvel_voor(adapter.haal_label(zending.extern_id), retour)
            naam = make_pdf_filename(zending.referentie, prefix="retourlabel")
            zending.label_pdf.save(naam, ContentFile(pdf), save=False)
            zending.status = LABEL_GEMAAKT
            zending.laatste_status_at = timezone.now()
            zending.save(update_fields=["label_pdf", "status", "laatste_status_at", "updated_at"])
    except VervoerderTijdelijkeFout:
        raise
    except VervoerderFout as exc:
        zending.status = FOUT
        zending.fout_melding = str(exc)[:500]
        zending.save(update_fields=["status", "fout_melding", "updated_at"])
        return False
    return True


def maak_retourlabel(tenant_id: int, retour_id: int) -> str:
    """Voer de stappen uit; geeft de uitkomst als kort woord (voor log en tests)."""
    # audit: geen gebruikersactie - systeemwerk na betaling; aanmelden en betalen zijn gelogd
    retour = (
        Retour.objects.select_related("order__customer", "tenant")
        .filter(pk=retour_id, tenant_id=tenant_id)
        .first()
    )
    if retour is None or retour.status != RetourStatus.BETAALD:
        return "niets"
    zending = _retour_zending(retour)
    if zending is None:
        logger.error("retourlabel_zonder_heen_zending", extra={"retour_id": retour.pk})
        log_activity(
            tenant=retour.tenant,
            actor=None,
            action="retourlabel_mislukt",
            target_type="order",
            target_id=retour.order_id,
            target_label=retour.order.order_number or "",
            changes={"retour_id": retour.pk, "reden": "geen heen-zending"},
        )
        return "geen_heen_zending"
    if not _vraag_retour_aan(retour, zending):
        return "fout"
    with transaction.atomic():
        bijgewerkt = Retour.objects.filter(
            tenant=retour.tenant_id, pk=retour.pk, status=RetourStatus.BETAALD
        ).update(status=RetourStatus.LABEL_VERSTUURD)
        if bijgewerkt:
            transaction.on_commit(lambda: _mail_label(retour))
    return "label_verstuurd" if bijgewerkt else "niets"


def _mail_label(retour: Retour) -> None:
    from notifications.email_queue.enqueue import enqueue

    email = retour.order.customer.email
    if not email:
        logger.warning("retourlabel_geen_email", extra={"retour_id": retour.pk})
        return
    enqueue(
        tenant_id=retour.tenant_id,
        mail_type="retour_label",
        recipient=email,
        context_ids={"retour_id": retour.pk},
        idempotency_key=f"retour-label-{retour.pk}",
    )


def plan_retourlabel(retour: Retour) -> None:
    """Laat het label maken zodra de transactie klaar is (betaald of gratis)."""
    # audit: geen gebruikersactie - plant systeemwerk in
    from integrations.tasks import maak_retourlabel_taak

    tenant_id, retour_id = retour.tenant_id, retour.pk
    transaction.on_commit(lambda: maak_retourlabel_taak.delay(tenant_id, retour_id))


def zet_retourlabel_mislukt(tenant_id: int, retour_id: int, reden: str) -> None:
    """Na de laatste mislukte poging: retour-zending op ``fout`` zodat de bakker het ziet."""
    # audit: geen gebruikersactie - systeemwerk na de laatste retry
    retour = (
        Retour.objects.filter(pk=retour_id, tenant_id=tenant_id).select_related("zending").first()
    )
    if retour is None or retour.zending is None or retour.zending.label_pdf:
        return
    zending = retour.zending
    zending.status = FOUT
    zending.fout_melding = reden[:500]
    zending.save(update_fields=["status", "fout_melding", "updated_at"])


def label_opnieuw_mogelijk(retour: Retour) -> bool:
    """Toont de orderdetail "Label opnieuw aanvragen"? Alleen als het echt vastzit.

    Betaald, nog geen label, en: geen zending, of mislukt, of al een kwartier aangevraagd
    zonder resultaat (de taak is dan klaar met proberen).
    """
    if retour.status != RetourStatus.BETAALD:
        return False
    zending = retour.zending
    if zending is None:
        return True
    if zending.label_pdf:
        return False
    return zending.status == FOUT or zending.updated_at < timezone.now() - timedelta(minutes=15)


def opnieuw_retourlabel(retour: Retour, actor: Any, request: Any = None) -> None:
    """Bakker vraagt het label opnieuw aan voor een betaalde retour zonder label."""
    from orders.services.retour_aanmelden import RetourGeweigerd

    zending = retour.zending
    if retour.status != RetourStatus.BETAALD or (zending is not None and zending.label_pdf):
        raise RetourGeweigerd(
            "Voor deze retour hoeft het label niet opnieuw aangevraagd te worden."
        )
    log_activity(
        tenant=retour.tenant,
        actor=actor,
        action="retourlabel_opnieuw",
        target_type="order",
        target_id=retour.order_id,
        target_label=retour.order.order_number or "",
        changes={"retour_id": retour.pk},
        request=request,
    )
    plan_retourlabel(retour)
