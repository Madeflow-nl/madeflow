"""Datamigratie-helper: kenmerk ``zonder_betaalweg_bedoeld`` op bestaande vaste bestellingen.

Koude blik 3, keuze van de productowner 1a. Vóór het kenmerk bestond, konden vaste bestellingen al
zonder betaalweg op rekening lopen: template ``on_account``, klant met 100% korting
(``CustomerAccount.discount_percentage >= 100``) en zonder rekening-vinkje. Die krijgen
het kenmerk, zodat de generator ze herkent als hun order ooit niet op nul uitvalt. In
productie (14 nov 2026) is dat alleen schedule 19.

Werkt met de ``apps``-registry van de migratie én met de live registry (tests).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any


def run(apps: Any) -> int:
    """Zet het kenmerk; geeft het aantal gewijzigde vaste bestellingen terug.

    Waarheids-contract: alleen vaste bestellingen met template-betaalwijze
    ``on_account``, afhalen, minstens één template-regel, en een klantaccount met
    100% korting zonder rekening-vinkje. Bij 100% korting kost afhalen altijd nul,
    ook met opties of tekst ("gratis is gratis", ``pricing.services``). Andere
    rijen blijven ongemoeid. Idempotent.

    Bewust niet de bronbestelling: die kan van vóór de korting zijn (schedule 19 in
    productie: bron KRS-2026-2663 van 13,25 via mollie, de afspraak zelf kost nul).
    """
    OrderSchedule = apps.get_model("recurring_orders", "OrderSchedule")
    ScheduleTemplateLine = apps.get_model("recurring_orders", "ScheduleTemplateLine")
    CustomerAccount = apps.get_model("accounts", "CustomerAccount")

    # tenant-unscoped: datamigratie over alle tenants, geen klantinput; de koppeling
    # klant -> account is per tenant (CustomerAccount.customer is uniek).
    accounts = {
        acc.customer_id: acc
        # tenant-unscoped: datamigratie over alle tenants, geen klantinput.
        for acc in CustomerAccount.objects.filter(
            discount_percentage__gte=Decimal("100"), allows_on_account=False
        )
    }
    # tenant-unscoped: datamigratie over alle tenants (zie hierboven).
    kandidaten = OrderSchedule.objects.filter(
        template__payment_method="on_account",
        template__fulfilment_type="pickup",
        customer_id__in=list(accounts),
        zonder_betaalweg_bedoeld=False,
    )
    ids = [
        schedule.pk
        for schedule in kandidaten
        if ScheduleTemplateLine.objects.filter(template_id=schedule.template_id).exists()
    ]
    # tenant-unscoped: alleen de ids die hierboven per klantaccount zijn gekozen.
    gewijzigd: int = OrderSchedule.objects.filter(pk__in=ids).update(zonder_betaalweg_bedoeld=True)
    return gewijzigd
