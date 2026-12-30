"""Taal van vaste bestellingen wijzigen, alleen voor toekomstige leveringen (COMMIT_59).

De enige aanleiding is een expliciete keuze van de klant via de bestaande taalvoorkeur
(`core.services.language_preference.set_language_preference`). Dan krijgen de lopende
vaste bestellingen van die klant de nieuwe taal; bestellingen, betalingen, mandaten en
events die al bestaan veranderen nooit. De generator leest de taal per run en schrijft de
afspraak alleen met `update_fields`, dus een gelijktijdige run maakt een bestelling in de
oude of de nieuwe taal, nooit een mengvorm, en zet de wijziging niet terug.
"""

from __future__ import annotations

from typing import Any

from django.db import transaction

from core.language_policy import require_selectable_language
from core.models import Tenant
from core.services.activity_log import log_activity
from customers.models import Customer
from recurring_orders.models import OrderSchedule


def wijzig_toekomstige_taal(
    *,
    tenant: Tenant,
    customer: Customer,
    language: str,
    actor: Any,
    request: Any = None,
) -> list[int]:
    """Zet de taal van de actieve vaste bestellingen van `customer`; geeft hun IDs terug.

    Waarheids-contract: alleen een vrijgegeven taal van deze tenant (nieuwe interactieve
    keuze), alleen afspraken van deze klant binnen deze tenant, gelockt en per afspraak
    gelogd. Een afspraak die al in de gekozen taal staat blijft ongemoeid.
    """
    if customer.tenant_id != tenant.pk:
        raise ValueError("Klant hoort bij een andere tenant.")
    code = require_selectable_language(tenant, language)
    gewijzigd: list[int] = []
    with transaction.atomic():
        schedules = (
            OrderSchedule.objects.for_tenant(tenant)
            .select_for_update(of=("self",))
            .filter(customer=customer, is_active=True)
            .exclude(language=code)
            .order_by("pk")
        )
        for schedule in schedules:
            oud = schedule.language
            schedule.language = code
            schedule.save(update_fields=["language", "updated_at"])
            gewijzigd.append(schedule.pk)
            log_activity(
                tenant=tenant,
                actor=actor,
                action="vaste_bestelling_taal_gewijzigd",
                target_type="order_schedule",
                target_id=schedule.pk,
                changes={"language": {"old": oud, "new": code}},
                request=request,
            )
    return gewijzigd
