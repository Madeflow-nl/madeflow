"""Reserveer direct: brood van vandaag vastleggen en de betaling starten.

Onder een slot op de winkel (één reservering tegelijk per winkel) kijkt de server
opnieuw of de winkel open is en of het gekozen brood er nog ligt. Zo ja: een
gastorder voor vandaag, een vastlegging van ``Tenant.reserveer_minuten`` en een
Mollie-betaling. Zo nee: ``NetVerkocht`` met de nieuwe stand, en er is niets
betaald. Zie ``docs/features/reserveer-direct.md``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

from django.core.exceptions import ImproperlyConfigured
from django.db import IntegrityError, transaction
from django.utils import timezone
from mollie.api.error import Error as MollieError

from core.logging import get_logger
from core.services.activity_log import log_activity
from customers.services.customer_lookup import get_or_create_customer_by_email
from orders.models import Order, PickupLocation
from orders.models.order import OrderCreatedVia
from orders.services.order_create import OrderLineInput, create_order
from orders.services.winkel_open import winkel_status
from payments.services import PaymentService
from production.models import OnlineReservering, ReserveringUitkomst
from production.services.winkelstand import winkelstand

if TYPE_CHECKING:
    from core.models import Tenant

logger = get_logger(__name__)


class ReserverenNietMogelijk(Exception):
    """Reserveren kan nu niet (uitgezet, winkel dicht of geen winkel). Niets aangemaakt."""


class NetVerkocht(Exception):
    """Wat de klant koos ligt er niet meer. ``vrij`` is de nieuwe stand per product."""

    def __init__(self, vrij: dict[int, int]) -> None:
        super().__init__("Net verkocht")
        self.vrij = vrij


class BetalingNietGestart(Exception):
    """Mollie startte niet; de vastlegging is meteen vrijgegeven."""


class NietOnlineTeReserveren(Exception):
    """Een orderregel van de bakkerij weigert dit (bv. product kan vandaag niet). Niets aangemaakt."""


class BetalingWordtGestart(Exception):
    """Herhaalde klik terwijl de eerste nog bij Mollie is: nog geen betaallink om te tonen."""


@dataclass(frozen=True)
class Reservering:
    order: Order
    checkout_url: str
    plain_token: str


@dataclass(frozen=True)
class Klant:
    naam: str
    email: str
    telefoon: str


def reserveer_vandaag(
    tenant: Tenant,
    keuze: dict[int, int],
    klant: Klant,
    *,
    idempotency_key: str,
    terug_url: Callable[[str], str],
    webhook_url: str,
    nu: datetime | None = None,
) -> Reservering:
    """Leg *keuze* (product-id -> aantal) vast voor vandaag en start de betaling.

    ``terug_url`` maakt van de trackingtoken de URL waar Mollie de klant heen
    terugstuurt. Fail-closed: zonder opt-in, met de winkel dicht, met een product
    dat er niet (meer) ligt of met een aantal onder 1 wordt er niets aangemaakt.
    """
    # audit: geen gebruikersactie - vastleggen logt in _leg_vast; hier alleen vrijgeven na Mollie-fout
    moment = nu or timezone.now()
    bestaand = _herhaling(tenant, idempotency_key)
    if bestaand is not None:
        return bestaand
    if not keuze or any(aantal < 1 for aantal in keuze.values()):
        raise NetVerkocht({})
    try:
        order, plain_token = _leg_vast(tenant, keuze, klant, idempotency_key, moment)
    except IntegrityError:
        # Twee tikken tegelijk met dezelfde sleutel: de andere legde al vast.
        bestaand = _herhaling(tenant, idempotency_key)
        if bestaand is None:
            raise
        return bestaand
    except ValueError as exc:
        # Een orderregel van de bakkerij (dag, minimumbedrag) weigert: alles is teruggedraaid.
        raise NietOnlineTeReserveren(str(exc)) from exc
    try:
        _payment, checkout_url = PaymentService(tenant=tenant).create_payment(
            order=order, redirect_url=terug_url(plain_token), webhook_url=webhook_url
        )
    except (MollieError, ImproperlyConfigured, ValueError) as exc:
        logger.error(
            "reserveer_betaling_niet_gestart", order_number=order.order_number, error=str(exc)
        )
        OnlineReservering.objects.filter(order=order, tenant=tenant).update(
            vast_tot=moment, uitkomst=ReserveringUitkomst.VERLOPEN
        )
        raise BetalingNietGestart from exc
    return Reservering(order=order, checkout_url=checkout_url, plain_token=plain_token)


def _herhaling(tenant: Tenant, idempotency_key: str) -> Reservering | None:
    """Tweede klik met dezelfde sleutel: dezelfde order en dezelfde betaalpagina."""
    order = (
        Order.objects.for_tenant(tenant)
        .filter(idempotency_key=idempotency_key, online_reservering__isnull=False)
        .first()
    )
    if order is None:
        return None
    if order.online_reservering.uitkomst == ReserveringUitkomst.VERLOPEN:
        raise BetalingNietGestart  # eerdere poging liep op Mollie stuk; nieuwe sleutel nodig
    checkout_url = PaymentService(tenant=tenant).get_pending_checkout_url(order)
    if not checkout_url:
        raise BetalingWordtGestart
    return Reservering(order=order, checkout_url=checkout_url, plain_token="")


@transaction.atomic
def _leg_vast(
    tenant: Tenant,
    keuze: dict[int, int],
    klant: Klant,
    idempotency_key: str,
    moment: datetime,
) -> tuple[Order, str]:
    winkel = _winkel_op_slot(tenant, moment)
    vrij = {
        regel.product_id: regel.vrij
        for regel in winkelstand(tenant, timezone.localtime(moment).date(), nu=moment)
    }
    if any(vrij.get(pk, 0) < aantal for pk, aantal in keuze.items()):
        raise NetVerkocht({pk: max(vrij.get(pk, 0), 0) for pk in keuze})
    customer = get_or_create_customer_by_email(
        tenant=tenant, name=klant.naam, email=klant.email, phone=klant.telefoon
    )
    order, plain_token = create_order(
        customer=customer,
        lines=[OrderLineInput(product_id=pk, quantity=aantal) for pk, aantal in keuze.items()],
        fulfilment_type="pickup",
        payment_method="mollie",
        tenant=tenant,
        pickup_date=timezone.localtime(moment).date(),
        pickup_location=winkel,
        idempotency_key=idempotency_key,
        # Gast, net als in de webshop: een getypt mailadres geeft geen recht op de korting
        # van een klantaccount (koude blik 15 nov 2026, bevinding 3).
        account=None,
        skip_capacity_check=True,  # de winkelstand hierboven is de grens
        check_lead_time=False,  # het brood ligt al in de winkel
        created_via=OrderCreatedVia.VANDAAG_RESERVERING,
    )
    # Het brood ligt er al: de bakdag is vandaag, ook bij een bakkerij met productiedagen
    # vooraf (anders telde de vastlegging nergens mee, koude blik 15 nov 2026).
    # Naam en telefoon zoals de klant ze nu typte: een bekend klantrecord wordt nooit
    # aangepast, maar de kassa moet zien wie er komt (koude blik bevinding 7).
    Order.objects.filter(pk=order.pk, tenant=tenant).update(
        production_date=timezone.localtime(moment).date(),
        billing_name=klant.naam,
        billing_phone=klant.telefoon,
    )
    OnlineReservering.objects.create(
        tenant=tenant,
        order=order,
        vast_tot=moment + timedelta(minutes=tenant.reserveer_minuten),
    )
    log_activity(
        tenant=tenant,
        actor=None,
        action="reserveer_direct_vastgelegd",
        target_type="order",
        target_id=order.pk,
        target_label=order.order_number or "",
        changes={"keuze": {str(pk): aantal for pk, aantal in keuze.items()}},
    )
    return order, plain_token


def _winkel_op_slot(tenant: Tenant, moment: datetime) -> PickupLocation:
    """Open winkel van deze bakkerij, met een rijslot: één reservering tegelijk."""
    if not (tenant.vandaag_reserveren and tenant.vandaag_te_koop_publiek):
        raise ReserverenNietMogelijk("Reserveren staat uit.")
    status = winkel_status(tenant, moment)
    if not status.open or status.locatie is None:
        raise ReserverenNietMogelijk("De winkel is nu dicht.")
    winkel: PickupLocation = PickupLocation.objects.select_for_update().get(
        pk=status.locatie.pk, tenant=tenant
    )
    return winkel


@dataclass(frozen=True)
class SamenvattingRegel:
    product_id: int
    naam: str
    aantal: int
    prijs: Decimal

    @property
    def totaal(self) -> Decimal:
        return self.prijs * self.aantal


def samenvatting(tenant: Tenant, keuze: dict[int, int]) -> list[SamenvattingRegel]:
    """De keuze met naam en gastprijs uit de openbare stand, voor de reserveerpagina.

    Alleen broden die nu in het venster staan, met een prijs; het aantal hooguit wat
    er vrij is. Leeg = niets meer te reserveren. Bindend is pas ``reserveer_vandaag``.
    """
    from production.services.vandaag_te_koop import vandaag_te_koop

    stand = vandaag_te_koop(tenant)
    regels = []
    for brood in stand.get("broden", []):
        aantal = min(keuze.get(brood["id"], 0), brood["vrij"])
        if aantal > 0 and brood.get("prijs"):
            regels.append(
                SamenvattingRegel(brood["id"], brood["naam"], aantal, Decimal(brood["prijs"]))
            )
    return regels


def uitkomst_voor_klant(order: Order) -> str:
    """Wat de terugkeerpagina toont: betaald, terugbetaald, mislukt of wachten.

    Alleen deze vier woorden; nooit naam, bedrag of andere gegevens van de order.
    """
    reservering = getattr(order, "online_reservering", None)
    if reservering is None:
        return "mislukt"
    if reservering.uitkomst == ReserveringUitkomst.TERUGBETAALD:
        return "terugbetaald"
    if order.status in ("processing", "ready_pickup", "completed"):
        return "betaald"
    if (
        order.status in ("failed", "cancelled")
        or reservering.uitkomst == ReserveringUitkomst.VERLOPEN
    ):
        return "mislukt"
    return "wachten"
