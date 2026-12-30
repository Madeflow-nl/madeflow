"""Klantnaam op een bestelling aanpassen (docs/features/bestelling-klantnaam.md).

De naam op de bestelling (``Order.billing_name``) is wat het bestellingenoverzicht,
de bestelpagina en het zoeken tonen. Twee wegen om hem te wijzigen:

- ``wijzig_bestelling_klantnaam``: de bakker past hem op één bestelling aan.
- ``neem_klantnaam_over``: de klant wordt op de klantkaart hernoemd; bestellingen
  die nog precies de oude klantnaam dragen gaan mee. Een bewust andere naam op een
  bestelling (bijvoorbeeld een cadeau-ontvanger) blijft staan.

Een genummerde factuur verandert in geen van beide gevallen: die heeft naam en adres
bij het aanmaken bevroren in ``Invoice.recipient_snapshot``. De service raakt geen
factuur, geen boeking en stuurt geen mail.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
from django.db import transaction
from django.http import HttpRequest
from django.utils import timezone

from core.services.activity_log import log_activity
from customers.models import Customer
from orders.models import Order

MAX_NAAM_LENGTE = 255


class KlantnaamOngeldig(ValueError):
    """De nieuwe naam is leeg of te lang (vangnet achter het formulier)."""


@dataclass(frozen=True)
class KlantnaamGewijzigd:
    oud: str
    nieuw: str
    # Factuurnummer als de bestelling al een factuur heeft: die houdt de oude naam.
    factuurnummer: str | None


def _schone_naam(naam: str) -> str:
    schoon = (naam or "").strip()
    if not schoon:
        raise KlantnaamOngeldig("De naam mag niet leeg zijn.")
    if len(schoon) > MAX_NAAM_LENGTE:
        raise KlantnaamOngeldig(f"De naam mag hooguit {MAX_NAAM_LENGTE} tekens zijn.")
    return schoon


def wijzig_bestelling_klantnaam(
    *,
    order: Order,
    naam: str,
    actor: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
) -> KlantnaamGewijzigd:
    """Zet de klantnaam op één bestelling. Geen mail, factuur blijft bevroren."""
    nieuw = _schone_naam(naam)
    with transaction.atomic():
        vergrendeld = Order.objects.select_for_update().get(pk=order.pk, tenant=order.tenant)
        oud = vergrendeld.billing_name or ""
        factuurnummer = vergrendeld.invoice.invoice_number if vergrendeld.invoice else None
        if oud != nieuw:
            vergrendeld.billing_name = nieuw
            vergrendeld.save(update_fields=["billing_name", "updated_at"])
            log_activity(
                tenant=vergrendeld.tenant,
                actor=actor,
                action="order_klantnaam_gewijzigd",
                target_type="order",
                target_id=vergrendeld.pk,
                target_label=vergrendeld.order_number or str(vergrendeld.pk),
                changes={"billing_name": {"old": oud, "new": nieuw}},
                request=request,
            )
    order.billing_name = nieuw
    return KlantnaamGewijzigd(oud=oud, nieuw=nieuw, factuurnummer=factuurnummer)


def neem_klantnaam_over(
    *,
    customer: Customer,
    oude_naam: str,
    actor: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
) -> int:
    """Hernoem de bestellingen van deze klant die nog precies de oude klantnaam dragen.

    Vergelijkt na het weghalen van spaties aan begin en eind, hoofdlettergevoelig:
    alleen wat echt de oude klantnaam was gaat mee. Geeft het aantal bestellingen terug.
    """
    oud = (oude_naam or "").strip()
    nieuw = (customer.name or "").strip()
    if not oud or not nieuw or oud == nieuw:
        return 0
    with transaction.atomic():
        kandidaten = Order.objects.for_tenant(customer.tenant).filter(
            customer=customer, billing_name__icontains=oud
        )
        ids = [o.pk for o in kandidaten.only("pk", "billing_name") if o.billing_name.strip() == oud]
        if not ids:
            return 0
        aantal: int = (
            Order.objects.for_tenant(customer.tenant)
            .filter(pk__in=ids)
            .update(billing_name=nieuw, updated_at=timezone.now())
        )
        log_activity(
            tenant=customer.tenant,
            actor=actor,
            action="klantnaam_naar_bestellingen",
            target_type="customer",
            target_id=customer.pk,
            target_label=nieuw,
            changes={"billing_name": {"old": oud, "new": nieuw}, "bestellingen": aantal},
            request=request,
        )
    return aantal
