"""Een sterren-beoordeling weghalen vanuit de klant-tijdlijn.

Een klant kan zich vergissen (de 1 ster van 5 okt 2026 met de tekst "verkeerd ingevuld ik
ben wel blij" is het levende voorbeeld), en tot nu toe was zo'n beoordeling alleen met een
datafix op de server te corrigeren. De bakker kan hem nu zelf weghalen.

De beoordeling zelf gaat echt weg: hij is de leesbron van de tijdlijnrij, dus alleen zo
verdwijnt de rij. Wat blijft is de audit-regel ``beoordeling_verwijderd`` met de BESTELLING
als target, net als de andere beoordelings-regels. Dat target is bewust: de klant-tijdlijn
leest ``ActivityLog`` op ``target_type="customer"``, dus een klant-target zou een nieuwe rij
op precies de plek zetten waar de bakker er juist een weghaalde.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from core.services.activity_log import log_activity
from products.models import ProductRating

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser

    from core.models import Tenant
    from customers.models import Customer

ACTIE_VERWIJDERD = "beoordeling_verwijderd"


def verwijder_beoordeling(
    *,
    rating: ProductRating,
    tenant: Tenant,
    customer: Customer,
    actor: AbstractBaseUser | AnonymousUser | None,
) -> str:
    """Verwijder ``rating`` en leg dat vast; geeft de productnaam terug voor de melding.

    Contract: de aanroeper heeft de beoordeling al binnen ``tenant`` en bij ``customer``
    opgehaald (``BeoordelingVerwijderForm``); deze functie controleert dat fail-closed
    opnieuw en doet niets als het niet klopt. De audit-regel hangt aan de bestelling.
    """

    if rating.customer_id != customer.pk or customer.tenant_id != tenant.pk:
        raise ValueError("Beoordeling hoort niet bij deze klant van deze bakkerij.")

    order = rating.order
    productnaam = rating.product.name
    sterren = rating.stars
    had_tekst = bool(rating.feedback)
    rating.delete()

    log_activity(
        tenant=tenant,
        actor=actor,
        action=ACTIE_VERWIJDERD,
        target_type="order",
        target_id=order.pk,
        target_label=order.order_number or str(order.pk),
        changes={"sterren": sterren, "product": productnaam, "had_tekst": had_tekst},
    )
    return productnaam
