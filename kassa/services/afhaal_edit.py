"""Service-wrapper: cashier wijzigt de regels van een afhaal-order (COMMIT_3).

De balie corrigeert een klaarstaande afhaal-order (aantal omhoog/omlaag, regel
eraf) door de BESTAANDE ``OrderEditService.update_order_lines`` te hergebruiken -
geen eigen regel-engine. Die service gebruikt ``can_edit_lines`` en is daarmee
cutoff-vrij (balie-pad): een vandaag-afhalen-order valt over de klant-cutoff maar
blijft aan de balie bewerkbaar.

Buitendeur = ``PickupEditLinesSerializer``; deze laag herhaalt de business-rules
fail-closed (ADR-0002 regel 2): tenant-scoped afhaal-order, minstens 1 regel,
elke ``line_id`` hoort bij de order.

COMMIT_4 (geld, rode kern) voegt ``record_pickup_cash_refund`` toe: de netto
eindafrekening voor de NEGATIEVE kant. Positief saldo (bijbetalen) loopt via het
bestaande settle-pad; nul = niets. Negatief (vooruitbetaalde order onder het
betaalde bedrag verlaagd) = contant terug aan de balie, vastgelegd als
``Refund``-record (geen Mollie-call). Server-leidend + fail-closed + idempotent.
De bijbehorende dagomzet-correctie is COMMIT_4b.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any
from uuid import UUID

from django.db import transaction
from django.utils.translation import gettext, gettext_noop

from core.models.audit_log import ActorType
from kassa.services.kaslade_betaling import la_van_betaling
from orders.models import Order
from orders.services.audit import log_kassa_cash_refund
from orders.services.contant_teruggave import boek_contante_teruggave
from orders.services.daily_revenue_correction import (
    handle_order_lines_changed_for_daily_revenue,
)
from orders.services.order_edit import OrderEditService
from orders.services.order_edit_revenue import line_deltas
from payments.models import Refund

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from core.models import Tenant


class AfhaalEditError(Exception):
    """Regel-wijziging kan niet op deze order (fail-closed)."""


VOUCHER_PAID_NO_REFUND = gettext_noop(
    "Op deze bestelling is met een cadeaubon betaald. Minder dan er al betaald is kan dan niet "
    "aan de kassa; vraag de eigenaar."
)


def _serialize_lines(order: Order) -> list[dict[str, Any]]:
    """Per-regel payload voor de kaart-refresh.

    Zelfde shape als de ``order_list_api``-payload (COMMIT_1): naam, aantal,
    variant/opties, tekst-op-product, stored displayprijs. Bewust hier herhaald
    i.p.v. ``order_list_api`` aan te raken (geen drive-by); de keys volgen die
    payload zodat de frontend (COMMIT_5) de kaart-inhoud uniform ververst.
    """
    return [
        {
            # id: de kassa-edit (COMMIT_5) POST't {line_id, quantity} terug.
            "id": line.id,
            "name": line.product.name if line.product else (line.line_description or ""),
            "image_url": line.product.image.url if line.product and line.product.image else "",
            "quantity": line.quantity,
            "options": [opt.get("name", "") for opt in (line.selected_options or [])],
            "custom_text": line.custom_text or "",
            "line_price_display": f"{line.display_total_incl_vat:.2f}",
        }
        for line in order.lines.all()
    ]


def update_pickup_order_lines(
    *,
    tenant: Any,
    order_id: int,
    lines: list[dict[str, Any]],
    actor: Any = None,
) -> dict[str, Any]:
    """Wijzig de regels van een afhaal-order aan de balie.

    ``lines`` = de te BEHOUDEN regels (``{line_id, quantity}``); regels die niet
    in de lijst staan worden verwijderd (``update_order_lines``-semantiek).

    Fail-closed (ADR-0002 regel 2), ook al valideert de serializer al:
      - order moet een tenant-scoped afhaal-order zijn (anders ``AfhaalEditError``),
      - minstens 1 regel (lege-order-blok; annuleren is aparte scope),
      - elke ``line_id`` moet bij de order horen (anders ``AfhaalEditError``),
      - ``OrderEditService.update_order_lines`` bewaakt de bewerkbaarheid
        (``can_edit_lines``) en weigert anders met ``OrderEditNotAllowed``.

    De prijs wijzigt niet aan de balie: per behouden regel sturen we de stored
    incl-stukprijs (``unit_price_incl_vat``) mee, die ``update_order_lines`` als
    ``price`` verwacht. Returnt het kaart-refresh-contract (mirror van de
    upsell-respons): nieuw totaal, openstaand saldo, regels.
    """
    if not lines:
        raise AfhaalEditError(gettext("Een order moet minstens 1 regel houden."))

    order = Order.objects.for_tenant(tenant).filter(pk=order_id, fulfilment_type="pickup").first()
    if order is None:
        raise AfhaalEditError(gettext("Onbekende afhaal-order."))

    # line_id -> stored incl-stukprijs + snapshot van de regels VÓÓR de mutatie.
    # De balie wijzigt aantal/verwijdert, niet de prijs; update_order_lines
    # verwacht price = unit_price_incl_vat. before_lines voedt de dagomzet-delta.
    before_lines = list(order.lines.all())
    price_by_line: dict[int, Decimal] = {line.id: line.unit_price_incl_vat for line in before_lines}
    updates: list[dict[str, Any]] = []
    for line in lines:
        line_id = int(line["line_id"])
        if line_id not in price_by_line:
            raise AfhaalEditError(gettext("Onbekende regel voor deze order."))
        updates.append(
            {
                "line_id": line_id,
                "quantity": int(line["quantity"]),
                "price": price_by_line[line_id],
            }
        )

    # Eén transactie: de regel-mutatie + de dagomzet-correctie zijn alles-of-niets.
    with transaction.atomic():
        OrderEditService().update_order_lines(
            order,
            updates,
            actor_user=actor,
            actor_type=ActorType.STAFF,
        )
        # COMMIT_4b: dagomzet-correctie voor het NETTO regel-verschil (teken-
        # agnostisch). Order niet in een dagomzet (cod/niet-voltooid) -> no-op;
        # gesynct vooruitbetaald -> negatieve correctie-DailyRevenue, idempotent.
        deltas = line_deltas(before_lines, order)
        if deltas:
            handle_order_lines_changed_for_daily_revenue(order, deltas)
        if order.tenant.gift_vouchers_in_use and order.refund_due > 0:
            from vouchers.services.restore import has_open_voucher_payment

            if has_open_voucher_payment(order):
                # "Contant terug" zou bontegoed als geld uit de la halen.
                raise AfhaalEditError(gettext(VOUCHER_PAID_NO_REFUND))

    # recalculate_totals (in de service) heeft order.total + total_tax al
    # gepersisteerd; outstanding_balance/refund_due lezen die stand. Geen refresh
    # nodig.
    return _settlement_response(order)


def _settlement_response(order: Order) -> dict[str, Any]:
    """Kaart-refresh-contract (mirror van de upsell-respons + COMMIT_4 terug_saldo).

    ``openstaand_saldo`` (> 0 = bijbetalen) en ``terug_saldo`` (> 0 = contant
    terug) zijn elkaars spiegel; minstens een van beide is altijd 0. De UI rekent
    nooit zelf - beide komen server-leidend mee.
    """
    return {
        "order_id": order.pk,
        "new_total": str(order.total),
        # 2 decimalen, consistent met order_list_api (de max()-properties geven
        # anders "0" i.p.v. "0,00"); de UI doet parseFloat, dus puur cosmetisch.
        "openstaand_saldo": f"{order.outstanding_balance:.2f}",
        "terug_saldo": f"{order.refund_due:.2f}",
        "lines": _serialize_lines(order),
    }


def record_pickup_cash_refund(
    *,
    tenant: Tenant,
    order_id: int,
    expected_refund: Decimal,
    idempotency_key: UUID,
    actor: User | None = None,
) -> dict[str, Any]:
    """Leg een contant-terug vast voor een verlaagde, vooruitbetaalde afhaal-order.

    Het terug te geven bedrag = ``Order.refund_due`` (server-leidend, nooit het
    client-bedrag). Fail-closed (ADR-0002 regel 2):
      - order moet een tenant-scoped afhaal-order zijn,
      - er moet een terug-saldo zijn (``refund_due > 0``),
      - ``expected_refund`` MOET gelijk zijn aan ``refund_due``,
      - idempotent: dezelfde ``idempotency_key`` levert 1 Refund (dubbel-tik veilig).

    Legt het bedrag vast als ``Refund``-record op de betaalde Payment
    (``mollie_refund_id=None``, status refunded) - contant uit de la, geen
    Mollie-call. De dagomzet-correctie is COMMIT_4b. Onder ``select_for_update``
    zodat een dubbel-tik serieel afhandelt.
    """
    key = str(idempotency_key)
    with transaction.atomic():
        order = (
            Order.objects.for_tenant(tenant)
            .select_for_update()
            .filter(pk=order_id, fulfilment_type="pickup")
            .first()
        )
        if order is None:
            raise AfhaalEditError(gettext("Onbekende afhaal-order."))

        # Idempotentie: al een Refund met deze key op deze order? -> niet nog eens.
        if Refund.objects.filter(payment__order=order, metadata__idempotency_key=key).exists():
            return _settlement_response(order)

        refund_due = order.refund_due
        if refund_due <= Decimal("0.00"):
            raise AfhaalEditError(gettext("Geen bedrag om terug te geven."))
        if tenant.gift_vouchers_in_use:
            from vouchers.services.restore import has_open_voucher_payment

            if has_open_voucher_payment(order):
                # Ook als de eigenaar buiten de kassa verlaagde: bontegoed gaat nooit contant terug.
                raise AfhaalEditError(gettext(VOUCHER_PAID_NO_REFUND))
        if expected_refund != refund_due:
            raise AfhaalEditError(gettext("Bedrag wijkt af van het server-saldo."))

        payment = order.payments.filter(status="paid").order_by("-id").first()
        if payment is None:
            raise AfhaalEditError(gettext("Geen betaling om vanaf terug te geven."))

        # Vóór de Refund: het online betaalde deel schuift van zijn tussenrekening naar de kas.
        boek_contante_teruggave(order, kaslade=la_van_betaling(payment), bedrag=refund_due)
        Refund.objects.create(
            payment=payment,
            mollie_refund_id=None,
            amount=refund_due,
            status=Refund.STATUS_REFUNDED,
            reason="kassa: afhaal-order verlaagd",
            metadata={"idempotency_key": key, "method": "contant"},
        )
        log_kassa_cash_refund(
            order,
            bedrag=refund_due,
            idempotency_key=key,
            actor_user=actor,
            actor_type=ActorType.STAFF,
        )

    # Verse order met lege relatie-cache zodat refund_due de net-gemaakte Refund ziet;
    # tenant-gescoped (defense-in-depth, ook al is order_id hierboven al gevalideerd).
    fresh_order = Order.objects.for_tenant(tenant).get(pk=order_id)
    return _settlement_response(fresh_order)
