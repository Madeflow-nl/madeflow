"""Een interne bestelling voor een eigen verkooppunt: bakken zonder omzet.

De bakker bestelt bij zijn eigen bakkerij voor de markt of de tweede winkel. Zo'n
bestelling is een gewone ``Order``, zodat productie, deegpot en limieten hem
vanzelf meetellen, maar met vier verschillen:

* merkteken ``created_via="intern"`` en de systeemklant van het punt;
* alle regels op prijs 0 en een ``OrderNoRevenue`` "Eigen verkooppunt", in
  dezelfde transactie: lukt dat niet, dan is er geen bestelling (fail-closed);
* geen mail (``should_send_processing_emails`` en ``should_send_baker_email``
  kennen het merkteken, en de systeemklant heeft geen e-mailadres);
* een limiet blokkeert nooit: via het override-pad gaat de bestelling door en
  landt het overschrijden in het activity-log, net als extra voor de winkel.

Ligt het deeg al vast (besluit productowner 13 dec, "1b"), dan mag het nog. De bestelling
eet eerst de winkel-extra op; wat daar niet in past staat in het resultaat als
``buiten_deeg``, zodat het scherm kan zeggen hoeveel de bakker er zelf bij moet
bakken. Zie docs/features/eigen-verkooppunten.md.
"""

from __future__ import annotations

import datetime
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db import transaction

from orders.models import Order, OrderCreatedVia, OrderLine, OrderNoRevenue
from orders.services.capacity_error import CapacityError, CapacityProblem
from orders.services.order_create import (
    OrderLineInput,
    create_order,
    log_capacity_override,
)

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser

    from core.models import Tenant
    from orders.models import PickupLocation

REDEN = "Eigen verkooppunt"
# "cod" gaat altijd direct naar in behandeling en kent geen betaaltermijn die
# afloopt; "not_paid" kan bij een bakkerij met vooruitbetalen pending blijven en
# 's nachts geannuleerd worden. Geld komt er toch niet aan te pas: prijs 0 en
# geen omzet.
_BETAALWIJZE = "cod"
_NUL = Decimal("0.00")


@dataclass(frozen=True)
class InterneBestelling:
    """De aangemaakte bestelling en wat er boven de plafonds uitkwam.

    ``buiten_deeg``: per product het aantal dat niet meer in het vastgelegde deeg
    (de winkel-extra) paste en dat de bakker er zelf bij moet bakken.
    ``boven_limiet``: per product wat boven een gewone limiet of de deegpot
    uitkwam terwijl het deeg nog niet vastlag; de webshop verkoopt dan niets meer.
    """

    order: Order
    buiten_deeg: dict[int, int] = field(default_factory=dict)
    boven_limiet: dict[int, int] = field(default_factory=dict)


def maak_interne_bestelling(
    tenant: Tenant,
    punt: PickupLocation,
    datum: datetime.date,
    regels: list[OrderLineInput],
    user: AbstractBaseUser | AnonymousUser | None,
) -> InterneBestelling:
    """Maak de interne bestelling van *punt* voor *datum*.

    Weigert (``ValueError``) een punt van een andere bakkerij en een locatie die
    geen eigen verkooppunt is, vóór er iets geschreven wordt.
    """
    if punt.tenant_id != tenant.pk:
        raise ValueError("Verkooppunt hoort niet bij deze bakkerij.")
    if not punt.is_eigen_verkooppunt:
        raise ValueError("Locatie is geen eigen verkooppunt.")

    from customers.services import systeemklant_voor_punt

    klant = systeemklant_voor_punt(punt)

    def maak(skip_capacity_check: bool) -> Order:
        order, _token = create_order(
            customer=klant,
            lines=regels,
            fulfilment_type="pickup",
            payment_method=_BETAALWIJZE,
            tenant=tenant,
            pickup_date=datum,
            pickup_location=punt,
            created_via=OrderCreatedVia.INTERN,
            actor=user,
            notify_customer=False,
            # Een eigen punt kent geen besteltermijn: de bakker beslist zelf.
            check_lead_time=False,
            skip_capacity_check=skip_capacity_check,
        )
        return order

    with transaction.atomic():
        problemen: list[CapacityProblem] = []
        try:
            order = maak(skip_capacity_check=False)
        except CapacityError as exc:
            problemen = list(exc.problems)
            order = maak(skip_capacity_check=True)
            log_capacity_override(order, problemen, actor=user)
        _zet_op_nul(order)
        OrderNoRevenue.objects.create(
            tenant=tenant, order=order, reason_label=REDEN, decided_by=_echte_user(user)
        )
    buiten_deeg, boven_limiet = _verdeel(problemen, tenant)
    return InterneBestelling(order=order, buiten_deeg=buiten_deeg, boven_limiet=boven_limiet)


def _zet_op_nul(order: Order) -> None:
    """Alle regels prijs 0, daarna het totaal via de gewone herberekening."""
    order.lines.all().update(
        unit_price=_NUL,
        unit_price_incl=_NUL,
        total_price=_NUL,
        total_tax=_NUL,
        promo_discount=_NUL,
        custom_text_fee=_NUL,
        custom_text_fee_incl=None,
    )
    order.recalculate_totals()


def herbereken_regels(order: Order, line: OrderLine | None = None) -> None:
    """Totalen opnieuw na een regelwijziging; een interne bestelling blijft op prijs 0.

    ``OrderEditService`` (bestelpagina, kassa, agent) roept dit aan in plaats van
    ``recalculate_totals``; zonder dit kreeg een interne bestelling via de prijslijst
    alsnog omzet (koude blik 18 dec 2026). ``line`` wordt na het op nul zetten ververst,
    zodat het antwoord van de service de echte prijs toont.
    """
    if not order.is_intern:
        order.recalculate_totals()
        return
    _zet_op_nul(order)
    if line is not None:
        line.refresh_from_db()


@contextmanager
def intern_blijft_nul(order: Order) -> Iterator[None]:
    """Regels bewerken op de bestelpagina: een interne bestelling blijft op prijs 0.

    "+ Product" prijst uit de prijslijst en de regel-update neemt de prijs van de
    pagina over; zonder dit kreeg een interne bestelling zo alsnog omzet. Voor een
    klantbestelling doet dit niets. De wijziging en het op nul zetten zijn één
    transactie.
    """
    # audit: geen eigen actie - de regelwijziging zelf logt via OrderEditService.
    if not order.is_intern:
        yield
        return
    with transaction.atomic():
        yield
        _zet_op_nul(order)


def _echte_user(user: AbstractBaseUser | AnonymousUser | None) -> Any:
    """De ingelogde medewerker voor ``decided_by``; anoniem of geen telt als niemand."""
    return user if user is not None and user.is_authenticated else None


def _verdeel(
    problemen: list[CapacityProblem], tenant: Tenant
) -> tuple[dict[int, int], dict[int, int]]:
    """Splits de overschrijding in "buiten het vastgelegde deeg" en "boven een limiet"."""
    from products.models import Product
    from products.services.prepared_layer import prepared_layer

    buiten_deeg: dict[int, int] = {}
    boven_limiet: dict[int, int] = {}
    for p in problemen:
        teveel = max(0, p.requested - p.available)
        if not teveel:
            continue
        product = Product.objects.for_tenant(tenant).filter(pk=p.product_id).first()
        deeg_vast = product is not None and (
            prepared_layer(product, p.fulfilment_date, tenant) is not None
        )
        doel = buiten_deeg if deeg_vast else boven_limiet
        doel[p.product_id] = doel.get(p.product_id, 0) + teveel
    return buiten_deeg, boven_limiet


def rond_interne_bestellingen_af(tenant: Tenant, vandaag: datetime.date) -> int:
    """Zet interne bestellingen van vóór *vandaag* op afgerond; geeft het aantal.

    Een interne bestelling wordt niet "opgehaald": hij gaat mee met de laadlijst.
    Zonder deze ronde bleef hij eeuwig in behandeling staan. Afronden is veilig:
    dagomzet, factuur en rapportage slaan het merkteken over. Via de gewone
    statusovergang, zodat de statuslog klopt; zonder mail.
    """
    from orders.services.order_status import OrderStatusService

    svc = OrderStatusService()
    open_ = (
        Order.objects.for_tenant(tenant)
        .filter(
            created_via=OrderCreatedVia.INTERN,
            status__in=("processing", "ready_pickup"),
            pickup_date__lt=vandaag,
        )
        .order_by("pk")
    )
    aantal = 0
    for order in open_:
        with transaction.atomic():
            svc.transition(
                order,
                "completed",
                via="system",
                reason="Interne bestelling na de afhaaldag afgerond",
                notify_customer=False,
            )
        aantal += 1
    return aantal
