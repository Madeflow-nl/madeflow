"""Regels voor digitale producten (gratis recepten per mail) in de checkout.

Eén bron voor de buitendeur (``OrderCreateSerializer``, nette 400) en het
fail-closed vangnet in ``place_webshop_order``; zelfde vorm als de boeking-regels
in ``orders/services/boeking.py``: een functie geeft de melding terug, of ``None``.
Zie docs/features/digitale-download.md.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from django.utils import timezone

from core.models import Tenant
from orders.models import Order, ReceptMail, ReceptMailSoort
from products.models import Product

# Tegen misbruik: een gratis bestelling laat MadeFlow mails sturen naar elk ingevuld
# adres. Recept-bestellingen plus "Mail opnieuw" samen, per adres per dag (14 okt 2026).
DAGGRENS_PER_ADRES = 10

ALLEEN_RECEPTEN_MELDING = "Er zit meer dan alleen recepten in je mandje. Kies bezorgen of ophalen."
KIES_DIGITAAL_MELDING = "Er zitten alleen recepten in je mandje: die krijg je per mail."
EEN_PER_RECEPT_MELDING = "Een recept kan maar één keer in je mandje."
NIET_BESCHIKBAAR_MELDING = "{naam} is nu niet te bestellen."
DAGGRENS_MELDING = "Je hebt vandaag al veel recepten besteld, probeer het morgen weer."
VASTE_BESTELLING_MELDING = "Een recept kan niet in een vaste bestelling. Bestel het los."
CADEAU_MELDING = "Een cadeau of actiecode kan niet bij een bestelling met alleen recepten."


def _digitale_producten(tenant: Tenant, product_ids: Sequence[int]) -> dict[int, Product]:
    """De digitale producten uit de mand, tenant-gescoped, in één query."""
    return {
        p.pk: p
        for p in Product.objects.for_tenant(tenant).filter(
            pk__in=set(product_ids), is_digitaal=True
        )
    }


def digitaal_mandfout(
    tenant: Tenant, regels: Sequence[tuple[int, int]], fulfilment_type: str
) -> str | None:
    """Geef de melding als de mand niet klopt met de digitale regels, anders ``None``.

    Contract: ``regels`` is (product-id, aantal) per orderregel. ``digital`` mag
    alleen met uitsluitend digitale regels; een mand met uitsluitend digitale
    regels moet ``digital`` zijn. Elk recept één keer, aantal 1, actief en met pdf.
    Een product van een andere tenant telt niet als digitaal (``create_order``
    weigert het op eigen grond).
    """
    if not regels:
        return None
    return _mandfout(
        _digitale_producten(tenant, [pid for pid, _n in regels]), regels, fulfilment_type
    )


def _mandfout(
    digitaal: Mapping[int, Product], regels: Sequence[tuple[int, int]], fulfilment_type: str
) -> str | None:
    alleen_digitaal = all(pid in digitaal for pid, _n in regels)
    if fulfilment_type == "digital" and not alleen_digitaal:
        return ALLEEN_RECEPTEN_MELDING
    if fulfilment_type != "digital" and alleen_digitaal:
        return KIES_DIGITAAL_MELDING
    per_product = Counter(pid for pid, _n in regels if pid in digitaal)
    if any(n > 1 for n in per_product.values()) or any(
        n != 1 for pid, n in regels if pid in digitaal
    ):
        return EEN_PER_RECEPT_MELDING
    for product in digitaal.values():
        if not product.is_active or not product.download_bestand:
            return NIET_BESCHIKBAAR_MELDING.format(naam=product.name)
    return None


def recept_acties_vandaag(tenant: Tenant, email: str, nu: datetime | None = None) -> int:
    """Tel recept-bestellingen plus "Mail opnieuw" van vandaag voor dit adres (per tenant)."""
    vandaag = timezone.localdate(nu or timezone.now())
    bestellingen = (
        Order.objects.for_tenant(tenant)
        .filter(
            fulfilment_type="digital",
            order_date__date=vandaag,
            customer__email__iexact=email,
        )
        .exclude(status="cancelled")
        .count()
    )
    opnieuw = (
        ReceptMail.objects.for_tenant(tenant)
        .filter(soort=ReceptMailSoort.OPNIEUW, verstuurd_op__date=vandaag, email__iexact=email)
        .count()
    )
    return int(bestellingen + opnieuw)


def digitaal_checkoutfout(tenant: Tenant, data: Mapping[str, Any]) -> str | None:
    """Alle digitale checkout-regels op de gevalideerde checkout-data.

    Mand (zie ``digitaal_mandfout``); geen recept in een vaste bestelling (die mailt
    elke levering niets, dus het recept hoort er niet in); alleen recepten gaat niet
    samen met een cadeau of actiecode (die regel moet ergens heen); daggrens.
    """
    lines = data.get("lines") or []
    regels = [(int(r["product_id"]), int(r["quantity"])) for r in lines]
    fulfilment_type = str(data.get("fulfilment_type") or "")
    if not regels:
        return None
    digitaal = _digitale_producten(tenant, [pid for pid, _n in regels])
    melding = _mandfout(digitaal, regels, fulfilment_type)
    if melding is not None:
        return melding
    if data.get("recurring_intent") is not None and digitaal:
        return VASTE_BESTELLING_MELDING
    if fulfilment_type != "digital":
        return None
    if any((data.get(veld) or "").strip() for veld in ("gift_code", "gift_token", "promo_code")):
        return CADEAU_MELDING
    return digitaal_daggrensfout(tenant, str(data.get("customer_email") or ""))


def digitaal_daggrensfout(tenant: Tenant, email: str, nu: datetime | None = None) -> str | None:
    """Geef de melding als dit adres vandaag de grens van gratis recept-acties bereikt heeft."""
    if recept_acties_vandaag(tenant, email, nu) >= DAGGRENS_PER_ADRES:
        return DAGGRENS_MELDING
    return None


def rond_digitaal_af(order: Order) -> None:
    """Handel een bestelling met alleen recepten af: verwerken, recepten mailen, afgerond.

    ``pending -> processing`` zonder factuur en zonder bevestigingsmail (de klant
    krijgt per recept een eigen mail; geen omzet, dus niets te factureren), daarna
    ``processing -> completed``: er valt niets klaar te zetten of op te halen.
    Idempotent: no-op als de order niet (meer) op ``pending`` staat, dus een dubbele
    submit of retry doet niets twee keer.
    """
    if not order.is_digital or order.status != "pending":
        return
    from orders.services.order_status import OrderStatusService

    service = OrderStatusService()
    service.transition(
        order,
        "processing",
        reason="Recepten per mail (gratis)",
        via="system",
        skip_auto_invoice=True,
        notify_customer=False,
    )
    service.transition(order, "completed", reason="Recepten gemaild", via="system")
    from orders.services.recept_mail import verstuur_recept_mails

    verstuur_recept_mails(order)
