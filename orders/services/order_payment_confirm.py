"""Bevestig dat een Mollie-betaallink-order echt betaald is en maak 'm definitief.

Eén gedeelde plek voor de order-betaalverzoek-betaald-logica: de order-webhook
(``payments/views_order_webhook.py``) leunt erop. Gespiegeld van
``invoice_payment_confirm.py``, maar orders kennen geen ``is_paid``-veld: de
betaling wordt als een ``Payment``-record (feit) vastgelegd zodat ``order.is_paid``
klopt (geen pakbon-drift) én de ``pending -> processing``-guard passeert.

Waarheids-contract van ``confirm_order_paid_from_mollie``:
- Betaald wordt bepaald via het echte ``paidAt``-veld van de Mollie payment-link,
  **nooit** via de webhook-payload (server-side check wint).
- **Fail-closed**: ontbrekende API-key, een Mollie/HTTP-fout, of een payment-link
  zonder ``paidAt`` laten de order pending en leggen geen ``Payment`` vast. Bij
  twijfel: niet betaald.
- **Idempotent**: is de betaling van deze link al vastgelegd, dan niets doen. Was
  de order op een andere manier betaald en is nu ook de link betaald, dan niets
  boeken maar een alert "dubbel betaald, terugbetalen" en een activiteit.
- Een ``not_paid``-order die via de link betaald wordt, houdt zijn betaalwijze; de
  betaalde ``Payment`` maakt hem betaald en de omzet volgt het afronddag-pad.
- Betaald op een geannuleerde order: error-log plus alert voor de bakker.
- Bij betaald: ``Payment`` (status ``paid``, ``amount=order.total``) vastleggen,
  ``pending -> processing`` transitioneren, en de gebruikersactie loggen.
- Tenant-isolatie: de Mollie-call gebruikt uitsluitend ``order.tenant.mollie_api_key``;
  nooit een terugval op ``settings.MOLLIE_API_KEY`` of een andere key.
"""

from __future__ import annotations

import logging
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from core.services.activity_log import log_activity

if TYPE_CHECKING:
    from orders.models import Order

logger = logging.getLogger(__name__)


def confirm_order_paid_from_mollie(order: Order) -> str:
    """Markeer `order` als betaald als de Mollie payment-link een `paidAt` heeft.

    Returnt een status-string (geen exceptions naar de caller voor Mollie/HTTP-
    fouten): ``already_paid`` (al betaald, niets gedaan), ``no_key`` (geen API-key,
    fail-closed), ``error`` (ontbrekende link of Mollie/HTTP-fout, fail-closed),
    ``not_paid`` (link nog niet betaald), ``paid`` (zojuist vastgelegd +
    definitief gemaakt), of ``double_paid`` (de order was al anders betaald en nu
    is ook de link betaald: niets geboekt, alert "terugbetalen" en een activiteit). Zie het module-waarheids-contract.
    """
    from payments.models import Payment

    # Een betaalde bijbetaling op een wijziging maakt de bestelling niet betaald (M5).
    betaald = list(order.payments.filter(status="paid", purpose=Payment.PURPOSE_ORDER))
    if betaald and _link_al_geboekt(order, betaald):
        return "already_paid"

    api_key = getattr(order.tenant, "mollie_api_key", "") or ""
    if not api_key:
        logger.warning("order_confirm_no_api_key", extra={"order_number": order.order_number})
        return "no_key"

    plink_id = order.mollie_payment_link_id
    if not plink_id:
        logger.warning("order_confirm_no_payment_link", extra={"order_number": order.order_number})
        return "error"

    try:
        from mollie.api.client import Client as MollieClient

        client = MollieClient()
        client.set_api_key(api_key)
        payment_link = client.payment_links.get(plink_id)
        paid_at_raw = payment_link.get("paidAt")
    except Exception:
        logger.exception("order_confirm_mollie_error", extra={"order_number": order.order_number})
        return "error"

    if not paid_at_raw:
        logger.info("order_confirm_not_paid", extra={"order_number": order.order_number})
        return "already_paid" if betaald else "not_paid"

    if betaald:
        # De order was al op een andere manier betaald (balie, eerdere betaling) en nu is
        # ook de link betaald: dubbel geld. Niets boeken, de bakker beslist (koude blik
        # 11 dec 2026, HOOG 2).
        _meld_dubbel_betaald(order, _betaald_bedrag(payment_link, order), plink_id)
        logger.error(
            "order_double_paid_via_link",
            extra={"order_number": order.order_number, "payment_link_id": plink_id},
        )
        return "double_paid"

    paid_at = parse_datetime(paid_at_raw)
    if paid_at is None:
        # Onverwachte vorm: val terug op nu i.p.v. de betaling te verliezen, maar log het.
        logger.warning(
            "order_confirm_paidat_unparseable",
            extra={"order_number": order.order_number, "paid_at_raw": paid_at_raw},
        )
        paid_at = timezone.now()

    bedrag = _betaald_bedrag(payment_link, order)
    Payment.objects.create(
        order=order,
        status="paid",
        amount=bedrag,
        method="mollie",
        paid_at=paid_at,
        metadata={"source": "order_payment_link", "payment_link_id": plink_id},
    )
    # Een not_paid-order houdt bewust zijn betaalwijze: de betaalde Payment maakt hem
    # betaald (is_paid), en de omzet volgt het afronddag-pad van revenue_selection
    # (paid_later), ook als de dag al geboekt is (nakomers). Omzetten naar mollie liet die
    # omzet in geen enkele dagomzet landen (hertest 11 dec 2026).
    _finalize_paid_order(order, bedrag)

    log_activity(
        tenant=order.tenant,
        actor=None,
        action="betaalverzoek_betaald",
        target_type="order",
        target_id=order.pk,
        target_label=order.order_number or "",
    )
    logger.info("order_confirm_paid", extra={"order_number": order.order_number})
    return "paid"


def _betaald_bedrag(payment_link: Any, order: Order) -> Decimal:
    """Het bedrag dat de klant via de link heeft betaald, zoals Mollie het meldt.

    De link krijgt zijn bedrag bij aanmaak en verandert daarna niet. Is de order
    tussen aanmaak en betaling opgehoogd, dan is er minder betaald dan het ordertotaal.
    Wie hier het ordertotaal boekt, boekt geld dat niet binnen is; met het bedrag van
    de link blijft het verschil zichtbaar als "bij te betalen" (beveiligingscheck
    16 nov 2026). Meldt Mollie geen leesbaar bedrag, dan valt de boeking terug op het
    ordertotaal en loggen we dat luid: een betaling raakt nooit zoek.
    """
    try:
        bedrag = payment_link.get("amount") or {}
        if bedrag.get("currency") == "EUR":
            waarde = Decimal(str(bedrag["value"]))
            if waarde > 0:
                return waarde
    except (AttributeError, KeyError, TypeError, InvalidOperation):
        pass
    logger.error(
        "order_confirm_link_amount_unreadable",
        extra={"order_number": order.order_number, "order_id": order.pk},
    )
    return order.total


def _link_al_geboekt(order: Order, betaald: list[Any]) -> bool:
    """Is de betaalde Payment van deze link al vastgelegd (webhook-herhaling)?

    Zonder link-id valt er niets te controleren: dan geldt de order gewoon als betaald.
    """
    plink_id = order.mollie_payment_link_id
    if not plink_id:
        return True
    return any((p.metadata or {}).get("payment_link_id") == plink_id for p in betaald)


def _meld_bakker(order: Order, bedrag: Decimal) -> None:
    """Alert "Betaling ontvangen zonder actieve bestelling"; faalveilig."""
    from alerts.services import AlertService

    try:
        AlertService.create_payment_without_activation_alert(order, amount=bedrag)
    except Exception:
        logger.exception("order_confirm_alert_failed", extra={"order_number": order.order_number})


def _meld_dubbel_betaald(order: Order, bedrag: Decimal, plink_id: str) -> None:
    """Dubbel betaald: alert "terugbetalen" voor de bakker en een activiteit op de order."""
    from alerts.services import AlertService

    try:
        AlertService.create_double_payment_alert(order, amount=bedrag)
    except Exception:
        logger.exception(
            "order_double_paid_alert_failed", extra={"order_number": order.order_number}
        )
    log_activity(
        tenant=order.tenant,
        actor=None,
        action="betaling_dubbel",
        target_type="order",
        target_id=order.pk,
        target_label=order.order_number or "",
        changes={"payment_link_id": plink_id, "bedrag": f"{bedrag:.2f}"},
    )


def _finalize_paid_order(order: Order, bedrag: Decimal | None = None) -> None:
    """Zet een zojuist-betaalde betaalverzoek-order van pending naar processing.

    Is de order NIET meer pending, dan doen we geen transitie. Een betaling op
    een reeds **geannuleerde** order is een geld-binnen-op-wees-order (grens-race:
    betaling vlak vóór ``expiresAt`` terwijl de auto-annulering al liep). Die is
    zeldzaam (de link verloopt gelijk met de order), maar mag NOOIT stil zijn:
    error-log plus een alert voor de bakker. De
    ``Payment`` is al vastgelegd, dus het geld is wel getraceerd.
    """
    if order.status == "cancelled":
        logger.error(
            "order_paid_after_cancellation",
            extra={"order_number": order.order_number, "order_id": order.pk},
        )
        # Geld binnen op een geannuleerde order: de bakker moet het zien (koude blik
        # 11 dec 2026, HOOG 1), niet alleen de logs.
        _meld_bakker(order, bedrag if bedrag is not None else order.total)
        return
    if order.status != "pending":
        return
    from orders.services.order_status import InvalidTransitionError, OrderStatusService
    from orders.services.retour_label import is_labelorder, na_labelbetaling

    labelorder = is_labelorder(order)
    try:
        # Retourlabel (docs/features/retour.md): stil betaald, geen orderbevestiging.
        OrderStatusService().transition(
            order,
            "processing",
            via="webhook",
            skip_auto_invoice=labelorder,
            notify_customer=not labelorder,
        )
    except InvalidTransitionError:
        logger.warning(
            "order_confirm_transition_failed",
            extra={"order_number": order.order_number, "status": order.status},
        )
    if labelorder:
        na_labelbetaling(order)
