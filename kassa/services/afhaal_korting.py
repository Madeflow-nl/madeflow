"""Korting of actiecode op een bestaande afhaal-order aan de balie (PLAN_KASSA_ACTIECODES).

Alleen op een order die nog niets betaald heeft en nog geen korting heeft (besluit 6): zo is er
nooit geld terug te geven. Onder een rijlock op de order, in één transactie met de
dagomzet-correctie. Een actiecode wordt hier verzilverd zoals bij het plaatsen
(``redeem_discount_into_order``); een cadeau- of sats-code kan niet op een afhaal-order.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils.translation import gettext, gettext_noop

from kassa.services.afhaal_edit import _settlement_response
from kassa.services.kassa_korting import (
    KORTING_AL_GEGEVEN,
    KassaKorting,
    KortingError,
    apply_handmatige_korting,
    met_klantmail,
    order_heeft_korting,
    prepare_kassa_korting,
)
from orders.models import Order
from orders.services.daily_revenue_correction import (
    handle_order_lines_changed_for_daily_revenue,
)
from orders.services.order_edit_revenue import line_deltas
from promotions.services.redemption_discount import redeem_discount_into_order

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser

    from core.models import Tenant

KORTING_AFHAAL_BETAALD = gettext_noop(
    "Op deze afhaal-order is al (een deel) betaald; korting kan niet meer."
)
KORTING_AFHAAL_CODE_SOORT = gettext_noop(
    "Deze code kan niet op een afhaal-order. Gebruik hem bij een nieuwe verkoop."
)
KORTING_AFHAAL_GEEN = gettext_noop(
    "Deze code geeft op deze bestelling geen korting (bijvoorbeeld onder het minimumbedrag)."
)
KORTING_AFHAAL_FACTUUR = gettext_noop("Deze bestelling is gefactureerd; de inhoud ligt vast.")
_KLAAR = ("completed", "cancelled", "refunded")


class AfhaalOnbekend(KortingError):
    """De afhaal-order bestaat niet (of hoort bij een andere bakkerij)."""


def _locked_open_pickup(tenant: Tenant, order_id: int) -> Order:
    order: Order | None = (
        Order.objects.for_tenant(tenant)
        .select_for_update(of=("self",))
        .filter(pk=order_id, fulfilment_type="pickup")
        .first()
    )
    if order is None:
        raise AfhaalOnbekend(gettext("Onbekende afhaal-order."))
    if order.status in _KLAAR:
        raise KortingError(gettext(KORTING_AFHAAL_BETAALD))
    if order.invoice_id is not None:
        raise KortingError(gettext(KORTING_AFHAAL_FACTUUR))
    betaling_loopt = order.payments.filter(status__in=("pending", "paid")).exists()
    if order.amount_paid > 0 or order.paid_via_split_parent or betaling_loopt:
        raise KortingError(gettext(KORTING_AFHAAL_BETAALD))
    if order_heeft_korting(order):
        raise KortingError(gettext(KORTING_AL_GEGEVEN))
    return order


def zet_korting_op_afhaalorder(
    *,
    tenant: Tenant,
    order_id: int,
    korting: KassaKorting,
    user: AbstractBaseUser | AnonymousUser | None,
) -> dict[str, Any]:
    """Zet de korting op de onbetaalde afhaal-order; geeft het kaart-refresh-contract terug."""
    vooraf = Order.objects.for_tenant(tenant).filter(pk=order_id, fulfilment_type="pickup").first()
    if vooraf is None:
        raise AfhaalOnbekend(gettext("Onbekende afhaal-order."))
    voorbereid = prepare_kassa_korting(
        tenant, met_klantmail(korting, vooraf.customer), payment_method=vooraf.payment_method
    )
    if not korting.is_handmatig and (voorbereid.promo is None or not voorbereid.promo.is_discount):
        raise KortingError(gettext(KORTING_AFHAAL_CODE_SOORT))
    if voorbereid.promo is not None and voorbereid.promo.kind == "sats":
        raise KortingError(gettext(KORTING_AFHAAL_CODE_SOORT))

    with transaction.atomic():
        order = _locked_open_pickup(tenant, order_id)
        before_lines = list(order.lines.all())
        if voorbereid.promo is not None:
            if redeem_discount_into_order(voorbereid.promo, order) <= 0:
                raise KortingError(gettext(KORTING_AFHAAL_GEEN))  # rolt terug, niets verbruikt
            order.recalculate_totals()
        else:
            apply_handmatige_korting(order, korting, user=user)
        deltas = line_deltas(before_lines, order)
        if deltas:
            handle_order_lines_changed_for_daily_revenue(order, deltas)
    order.refresh_from_db()
    return _settlement_response(order)
