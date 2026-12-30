"""Open webshoporder na terugkomst uit Mollie (docs/features/checkout-post.md, punt 5).

De browser bewaart na "Online betalen" het tracking-token van de order. Komt de klant
terug zonder te betalen, dan vraagt hij hier of die order nog openstaat, en kan hij hem
laten vervallen om zijn mandje aan te passen ("Iets aanpassen in je bestelling").

Waarheids-contract:
- Alleen webshoporders met online betalen (Mollie) van deze tenant tellen; al het
  andere is voor de klant "niet gevonden".
- Open = ``pending`` of ``failed``. Betaald = een status na activering. De rest
  (geannuleerd, terugbetaald) is vervallen.
- Nooit automatisch annuleren: de order blijft open tot de klant kiest, de bakker
  annuleert of de verloopjob (``order_expiry_days``) hem opruimt. Een lopende
  overboeking of een betaling in een ander tabblad wordt zo nooit stil gestopt.
- ``datum_voorbij``: de afhaal- of bezorgdatum is voorbij, of de bestelgrens voor
  die dag is verstreken (``is_cutoff_passed``). Dan geen "Verder met betalen"
  (geen betaallink, geen retry-url), alleen "Iets aanpassen". Dezelfde functie
  bewaakt de retry-route (shop/views/status.py), zodat ook een mislukt-pagina of
  herinneringsmail geen voorbije dag meer laat afrekenen.
- Vervallen loopt via het bestaande annuleerpad (``OrderCancelService``, zonder mail,
  ``via="webshop"``): status cancelled stopt de herinneringen en geeft de capaciteit
  vrij. Fail-closed: zegt Mollie dat er betaald is, of is Mollie niet te bereiken, dan
  verandert er niets.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import transaction
from django.utils import timezone

from core.logging import get_logger
from orders.models import Order, OrderCreatedVia
from orders.services.cutoff import is_cutoff_passed

if TYPE_CHECKING:
    from django.http import HttpRequest

    from core.models import Tenant
    from payments.models import Payment
    from payments.services import PaymentService
    from pricing.services import CutoffResult

logger = get_logger(__name__)

OPEN = "open"
BETAALD = "betaald"
VERVALLEN = "vervallen"

_OPEN_STATUSSEN = frozenset({"pending", "failed"})
_BETAALD_STATUSSEN = frozenset({"processing", "ready_pickup", "ready_shipping", "completed"})
# Mollie-statussen waarin het geld (vrijwel) binnen is: nooit annuleren.
_MOLLIE_BETAALD = frozenset({"paid", "authorized"})
_REDEN = "De klant past de bestelling aan in de webshop."


@dataclass(frozen=True)
class OpenOrderStand:
    """Wat de kaart "Je bestelling staat nog open" nodig heeft."""

    toestand: str
    order: Order
    checkout_url: str | None
    regels: list[tuple[str, int]]
    totaal: Decimal
    datum_voorbij: bool = False


def zoek_webshoporder(token: str, tenant: Tenant) -> Order | None:
    """De webshoporder met online betalen bij dit token, alleen binnen ``tenant``."""
    order = Order.get_by_tracking_token(token, tenant)
    if order is None or order.created_via != OrderCreatedVia.WEBSHOP:
        return None
    return order if order.payment_method == "mollie" else None


def is_webshoporder(order: Order) -> bool:
    """Webshoporder, ook van vóór ``created_via`` (leeg, met token en online betalen)."""
    if order.created_via == OrderCreatedVia.WEBSHOP:
        return True
    return not order.created_via and bool(order.tracking_token) and order.payment_method == "mollie"


def datum_voorbij(order: Order) -> bool:
    """Webshoporder waarvan de afhaal- of bezorgdag niet meer te bestellen is; dan niet betalen.

    Voorbij = de dag ligt vóór vandaag, of de bestelgrens voor die dag is verstreken
    (``is_cutoff_passed`` met de effectieve grens van account, prijscategorie en
    tenant, zoals bij het kiezen van de dag in de checkout; bij twijfel tussen klant-
    en gastgrens wint de soepelste). Besluit
    12 okt: wat niet meer besteld kan worden, kan ook niet meer betaald worden.
    Alleen webshoporders: een bestelling uit de backoffice of de kassa mag na de
    dag nog betaald worden (achteraf afrekenen).
    """
    if not is_webshoporder(order):
        return False
    dag = order.pickup_date or order.delivery_date
    if dag is None:
        return False
    nu = timezone.localtime(timezone.now())
    if dag < nu.date():
        return True
    return all(
        is_cutoff_passed(dag, nu, grens.cutoff_time, grens.order_cutoff_days)
        for grens in _bestelgrenzen(order)
    )


def _bestelgrenzen(order: Order) -> list[CutoffResult]:
    """De grens van de klant én die van een gast; voorbij pas als beide verstreken zijn.

    Een gast op het adres van een bestaande klant rekende in de checkout met de
    standaardcategorie zonder account (``resolve_checkout_price_context``), maar de
    order hangt aan de bestaande klant. Welke grens toen gold weten we niet zeker,
    dus de soepelste wint: nooit ten onrechte niet kunnen betalen.
    """
    from pricing.services import get_effective_cutoff
    from products.models import PriceCategory

    klant = order.customer
    account = getattr(klant, "customeraccount", None) if klant else None
    if account is not None and not account.is_active:
        account = None
    standaard = PriceCategory.objects.filter(tenant=order.tenant, is_default=True).first()
    return [
        get_effective_cutoff(order.tenant, klant.price_category if klant else None, account),
        get_effective_cutoff(order.tenant, standaard, None),
    ]


def toestand_van(order: Order) -> str:
    """``open``, ``betaald`` of ``vervallen``; puur, op de orderstatus."""
    if order.status in _OPEN_STATUSSEN:
        return OPEN
    return BETAALD if order.status in _BETAALD_STATUSSEN else VERVALLEN


def _betaaldienst(order: Order) -> PaymentService | None:
    from django.core.exceptions import ImproperlyConfigured

    from payments.services import PaymentService

    try:
        return PaymentService(tenant=order.tenant)
    except ImproperlyConfigured:
        return None


def open_order_stand(token: str, tenant: Tenant) -> OpenOrderStand | None:
    """Stand van de order bij ``token``; ``None`` = niet gevonden (andere tenant, geen webshop).

    Open en ``datum_voorbij``: geen betaallink. Bij een open ``pending`` order ook de nog geldige Mollie-betaallink (fail-open:
    geen link = de browser start een nieuwe betaling via de bestaande retry-route).
    """
    # audit: geen gebruikersactie - readonly opvragen door de browser
    order = zoek_webshoporder(token, tenant)
    if order is None:
        return None
    toestand = toestand_van(order)
    voorbij = toestand == OPEN and datum_voorbij(order)
    checkout_url = None
    if toestand == OPEN and order.status == "pending" and not voorbij:
        dienst = _betaaldienst(order)
        checkout_url = dienst.get_pending_checkout_url(order) if dienst else None
    regels = [
        (line.product.name if line.product else (line.line_description or ""), line.quantity)
        for line in order.lines.select_related("product").order_by("pk")
        if not (line.product and line.product.is_shipping_fee)
    ]
    return OpenOrderStand(
        toestand=toestand,
        order=order,
        checkout_url=checkout_url,
        regels=regels,
        totaal=order.total or Decimal("0"),
        datum_voorbij=voorbij,
    )


def _stop_bij_mollie(dienst: PaymentService, payment: Payment) -> bool:
    """Stop een open Mollie-betaling; ``True`` als hij al betaald is (dan niets doen).

    Annuleerbaar = ``payments.delete`` en lokaal ``cancelled``. Niet annuleerbaar (bij
    iDEAL meestal): laten verlopen; betaalt de klant hem toch nog, dan zet de webhook
    een melding voor de bakker klaar (``create_payment_without_activation_alert``).
    Een Mollie- of netwerkfout gaat door naar de aanroeper (fail-closed).
    """
    from mollie.api.error import UnprocessableEntityError

    mollie_id = str(payment.mollie_payment_id)
    mollie_betaling = dienst.client.payments.get(mollie_id)
    if str(mollie_betaling.status or "") in _MOLLIE_BETAALD:
        return True
    if not mollie_betaling.is_cancelable:
        return False
    try:
        dienst.client.payments.delete(mollie_id)
    except UnprocessableEntityError:
        # Race: net niet meer annuleerbaar. Opnieuw lezen: betaald = niets doen.
        return str(dienst.client.payments.get(mollie_id).status or "") in _MOLLIE_BETAALD
    from payments.pin_attempt import pin_attempt_state
    from payments.pin_attempt_log import SOURCE_STOP, record_pin_transition

    before = pin_attempt_state(payment)
    payment.status = "cancelled"
    payment.save(update_fields=["status", "updated_at"])
    # Alleen voor een pinbetaling komt hier een logboekregel (ADR-0020); anders niets.
    record_pin_transition(payment, before=before, source=SOURCE_STOP)
    return False


def _mollie_al_betaald(order: Order) -> bool:
    """Stop alle open Mollie-betalingen van de order; ``True`` zodra er een betaald is."""
    open_betalingen = list(
        order.payments.filter(status="pending").exclude(mollie_payment_id__isnull=True)
    )
    if not open_betalingen:
        return False
    dienst = _betaaldienst(order)
    if dienst is None:
        raise ValueError("Online betalen is bij deze bakkerij niet ingesteld.")
    return any(_stop_bij_mollie(dienst, payment) for payment in open_betalingen)


def laat_open_order_vervallen(
    token: str, tenant: Tenant, request: HttpRequest | None = None
) -> str | None:
    """Laat de open order bij ``token`` vervallen; geeft de toestand erna.

    ``None`` = niet gevonden. ``betaald`` = er is (net) betaald, niets gewijzigd.
    ``vervallen`` = geannuleerd (of was dat al: idempotent). Mollie- of netwerkfout:
    de exceptie gaat door, er is niets gewijzigd.
    """
    from core.services.activity_log import log_activity
    from orders.services.order_cancel import OrderCancelService
    from orders.services.order_status import OrderStatusService

    order = zoek_webshoporder(token, tenant)
    if order is None:
        return None
    if toestand_van(order) != OPEN:
        return toestand_van(order)
    # Mollie buiten de transactie: geen databaselock tijdens HTTP.
    if _mollie_al_betaald(order):
        logger.info("open_order_vervallen_geweigerd_betaald", order_number=order.order_number)
        return BETAALD
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order.pk, tenant=tenant)
        if toestand_van(order) != OPEN:  # webhook was ons voor
            return toestand_van(order)
        if order.status == "failed":
            # failed -> cancelled bestaat niet (de kassa leunt daarop); failed -> pending
            # wel, zonder side-effects. Twee regels in het statuslog, beide via webshop.
            OrderStatusService().transition(order, "pending", reason=_REDEN, via="webshop")
        OrderCancelService().cancel(order, reason=_REDEN, notify_customer=False, via="webshop")
        log_activity(
            tenant=tenant,
            actor=None,
            action="webshop_order_vervallen",
            target_type="order",
            target_id=order.pk,
            target_label=order.order_number or "",
            changes={"status": {"old": "open", "new": "cancelled"}},
            request=request,
        )
    from orders.services.paid_on_cancel import alert_if_money_on_cancelled

    # Een al betaalde bijbetaling verdwijnt niet stil met de annulering.
    alert_if_money_on_cancelled(order)
    return VERVALLEN
