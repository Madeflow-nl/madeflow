"""Retourlabel betalen (docs/features/retour.md, Label betalen en versturen).

Besluit 5 okt 2026 (1a): de klant betaalt het label via een kleine eigen
bestelling "Retourlabel" met de bestaande order-betaallink. Zo blijft
``payment_exactly_one_target`` ongemoeid en loopt de omzet via de dagomzet. De
labelbestelling heeft geen leverdatum en geen verzendsoort, dus geen pakbon, geen
productie en niet in Bestellingen > Per post. Bij betaald stuurt de statusovergang
geen orderbevestiging (``is_labelorder``); de retour gaat naar ``betaald``.
"""

from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from core.services.activity_log import log_activity
from orders.models import Order, OrderCreatedVia, Retour, RetourStatus
from orders.services.order_line_writer import _create_order_line
from orders.services.order_payment_link import create_order_payment_link
from products.models import PriceCategory
from products.services.verzendproduct import ensure_verzendproduct


class LabelbetalingGeweigerd(ValueError):
    """Geen betaalverzoek mogelijk; de tekst is een hele zin voor de klant."""


def is_labelorder(order: Order) -> bool:
    """Is dit de labelbestelling van een retour? (stil betaald, geen bevestigingsmail)."""
    return Retour.objects.filter(tenant=order.tenant_id, labelorder=order).exists()


def _maak_labelorder(retour: Retour) -> Order:
    tenant = retour.tenant
    product = ensure_verzendproduct(tenant, "retourlabel")
    retail = PriceCategory.objects.for_tenant(tenant).get(slug="retail")
    order = Order.objects.create(
        tenant=tenant,
        customer=retour.order.customer,
        created_via=OrderCreatedVia.WEBSHOP,
        status="pending",
        payment_method="mollie",
        fulfilment_type="delivery",
        order_date=timezone.now(),
        total=0,
        notes=f"Retourlabel bij bestelling {retour.order.order_number}",
    )
    _create_order_line(order, product, 1, retail)
    order.recalculate_totals()
    order.save()
    return order


def start_labelbetaling(retour: Retour) -> str:
    """Betaallink voor het retourlabel; idempotent (tweede klik = dezelfde link)."""
    with transaction.atomic():
        retour = Retour.objects.for_tenant(retour.tenant).select_for_update().get(pk=retour.pk)
        if retour.gratis or retour.status != RetourStatus.AANGEMELD:
            raise LabelbetalingGeweigerd("Voor deze retour hoef je niets (meer) te betalen.")
        from orders.services.retour_aanmelden import via_vervoerder_verstuurd

        if not via_vervoerder_verstuurd(retour.order):
            # Koppeling sinds het aanmelden uitgezet: niet laten betalen voor een label dat niet kan komen.
            raise LabelbetalingGeweigerd(
                "Een retourlabel kan nu niet gemaakt worden. Neem contact op met de bakkerij."
            )
        # Verlopen (door de nachtjob geannuleerd) of nog nooit gemaakt: nieuwe labelbestelling
        # met een nieuwe link. Een betaalde labelbestelling blijft staan.
        nieuw = retour.labelorder is None or retour.labelorder.status == "cancelled"
        if nieuw:
            retour.labelorder = _maak_labelorder(retour)
            retour.save(update_fields=["labelorder"])
    labelorder = retour.labelorder
    assert labelorder is not None
    # Na betalen terug naar de statuspagina van de bestelling waar de retour bij hoort.
    url = create_order_payment_link(
        labelorder, terug_pad=f"/bestelling/{retour.order.tracking_token}/"
    )
    if not url:
        raise LabelbetalingGeweigerd("Betalen lukt nu niet. Probeer het later nog eens.")
    if nieuw:
        log_activity(
            tenant=retour.tenant,
            actor=None,
            action="retourlabel_betaalverzoek",
            target_type="order",
            target_id=retour.order_id,
            target_label=retour.order.order_number or "",
            changes={"retour_id": retour.pk, "labelorder_id": labelorder.pk},
        )
    return url


def na_labelbetaling(labelorder: Order) -> Retour | None:
    """De labelbestelling is betaald: retour naar ``betaald`` en het label laten maken.

    Idempotent: een tweede webhook of een retour die al verder is, doet niets.
    """
    # audit: geen gebruikersactie - Mollie-webhook; betaling is al gelogd als betaalverzoek_betaald
    with transaction.atomic():
        retour: Retour | None = (
            Retour.objects.filter(tenant=labelorder.tenant_id, labelorder=labelorder)
            .select_for_update()
            .first()
        )
        if retour is not None and retour.gratis:
            _meld_betaald_maar_gratis(retour, labelorder)
            return retour
        if retour is None or retour.status != RetourStatus.AANGEMELD:
            return retour
        retour.status = RetourStatus.BETAALD
        retour.save(update_fields=["status"])
        from integrations.services.retour_zending import plan_retourlabel

        plan_retourlabel(retour)
    return retour


def _meld_betaald_maar_gratis(retour: Retour, labelorder: Order) -> None:
    """De klant betaalde het label terwijl de bakker de retour al gratis maakte.

    Niet stil laten liggen en niet vanuit een webhook zelf terugstorten: de bakker krijgt
    een melding in de bel met wat er terug moet (koude blik 8 okt).
    """
    from django.conf import settings
    from django.urls import reverse

    from alerts.services import AlertService

    bedrag = f"€ {labelorder.total:.2f}".replace(".", ",")
    AlertService.create(
        tenant=retour.tenant,
        alert_type="retourlabel_dubbel_betaald",
        title=f"Retourlabel betaald terwijl de retour gratis was ({labelorder.order_number})",
        message=f"Betaal de klant {bedrag} terug via deze labelbestelling.",
        link=reverse(
            "orders:detail", kwargs={"order_id": labelorder.pk}, urlconf=settings.ROOT_URLCONF
        ),
        related_object_type="retour",
        related_object_id=retour.pk,
    )
    log_activity(
        tenant=retour.tenant,
        actor=None,
        action="retourlabel_betaald_maar_gratis",
        target_type="order",
        target_id=retour.order_id,
        target_label=retour.order.order_number or "",
        changes={"retour_id": retour.pk, "labelorder_id": labelorder.pk},
    )
