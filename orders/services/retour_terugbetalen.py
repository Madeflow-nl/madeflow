"""Retour terugbetalen via de creditfactuur-route (docs/features/retour.md, Terugbetalen).

Besluit 5 okt 2026 (1a): heeft de webshoporder nog geen factuur, dan maakt
MadeFlow die en zet hem meteen op betaald zoals het automatische factuurpad doet
(``is_paid`` bij een betaalde Payment plus ``flag_payment_pending``).
Daarna één creditfactuur voor de ontvangen regels via
``create_credit_note_with_refund``: die stort via Mollie terug en raakt de order niet.
Het geld-feit blijft op de creditfactuur; ``Retour.creditfactuur`` wijst ernaar en
maakt de stap idempotent. Fail-closed: twijfel over de factuurregels = stoppen.

Verzendkosten (art. 6:230r BW, ACM: consument.acm.nl/aankoop-dienst-annuleren/bedenktijd):
komt met deze retour de hele bestelling terug, dan gaan ook de oorspronkelijke
verzendkosten mee op de creditfactuur. Bij een gedeeltelijke retour niet. "Hele bestelling"
telt over alle retouren van de order (een tweede retour kan de bestelling compleet maken);
regels van EUR 0 tellen niet mee. Een product dat niet terug kan (bv. brood) houdt de
bestelling onvolledig, dus dan geen verzendkosten. Het retourlabel betaalt de klant zelf,
zoals vooraf gemeld. Al gecrediteerde verzendkosten worden nooit nog eens teruggestort.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, NamedTuple

from django.db.models import Sum
from django.utils import timezone

from core.exceptions import InvoiceValidationError
from core.logging import get_logger
from core.services.activity_log import log_activity
from orders.models import Invoice, Order, Retour, RetourRegel, RetourStatus
from orders.services.credit_refund_service import start_credit_refund
from orders.services.retour_aanmelden import RetourGeweigerd

if TYPE_CHECKING:
    from orders.services.credit_refund_route import CreditRefundRoute

logger = get_logger(__name__)


class RetourTerugbetaling(NamedTuple):
    creditfactuur: Invoice
    route: CreditRefundRoute
    nieuw: bool


def factuur_voor_retour(order: Order, actor: Any) -> Invoice:
    """De factuur van de order; zo nodig gemaakt en, als de order betaald is, op betaald."""
    # audit: geen gebruikersactie - stap van betaal_retour_terug (logt); create_invoice_for_order logt zelf
    from orders.services.accounting_payment_sync import flag_payment_pending
    from orders.services.invoice_service import create_invoice_for_order

    factuur: Invoice = order.invoice or create_invoice_for_order(order, order.tenant, actor=actor)
    if not factuur.is_paid and order.payments.filter(status="paid").exists():
        # Zelfde regel als OrderStatusService._auto_create_invoice (trace COMMIT_23).
        factuur.is_paid = True
        factuur.paid_at = timezone.now()
        factuur.save(update_fields=["is_paid", "paid_at"])
        flag_payment_pending(factuur)
    return factuur


def _correcties(factuur: Invoice, retour: Retour) -> list[dict[str, int]]:
    """Ontvangen regels als ``{"line_index", "new_quantity"}`` op de factuursnapshot.

    De snapshot volgt de orderregels in hun eigen volgorde (``order``, ``id``); per
    regel moet het product kloppen, anders stoppen (nooit de verkeerde regel crediteren).
    """
    nummer = retour.order.order_number or ""
    indices = [
        i
        for i, item in enumerate(factuur.line_items)
        if item.get("type") != "order_header" and item.get("order_reference", nummer) == nummer
    ]
    orderregels = list(retour.order.lines.select_related("product"))
    if len(indices) != len(orderregels):
        raise RetourGeweigerd(
            "De factuur past niet bij de bestelling; betaal deze retour handmatig terug."
        )
    index_van = {regel.pk: idx for regel, idx in zip(orderregels, indices, strict=True)}
    correcties = []
    for regel in retour.regels.select_related("orderregel"):
        if not regel.ontvangen_aantal:
            continue
        idx = index_van[regel.orderregel_id]
        item = factuur.line_items[idx]
        if item.get("product_id") != regel.orderregel.product_id:
            raise RetourGeweigerd(
                "De factuur past niet bij de bestelling; betaal deze retour handmatig terug."
            )
        correcties.append(
            {"line_index": idx, "new_quantity": int(item["quantity"]) - regel.ontvangen_aantal}
        )
    if correcties and _hele_bestelling_terug(retour, orderregels):
        correcties += _verzendkosten_correcties(factuur, orderregels, index_van)
    return correcties


def _hele_bestelling_terug(retour: Retour, orderregels: list[Any]) -> bool:
    """Is met deze retour alles van de bestelling terug? Telt over alle retouren van de order."""
    ontvangen = dict(
        RetourRegel.objects.filter(
            retour__tenant=retour.tenant_id,
            retour__order=retour.order_id,
            retour__status__in=(RetourStatus.ONTVANGEN, RetourStatus.TERUGBETAALD),
        )
        .values("orderregel")
        .annotate(totaal=Sum("ontvangen_aantal"))
        .values_list("orderregel", "totaal")
    )
    productregels = [
        r
        for r in orderregels
        if not (r.product and r.product.is_shipping_fee) and r.total_price != 0
    ]
    return bool(productregels) and all(
        (ontvangen.get(r.pk) or 0) >= r.quantity for r in productregels
    )


def _verzendkosten_correcties(
    factuur: Invoice, orderregels: list[Any], index_van: dict[int, int]
) -> list[dict[str, int]]:
    """Correcties die de nog niet gecrediteerde verzendregels op nul zetten."""
    from orders.services.credit_note_service import credited_quantity

    correcties = []
    for regel in orderregels:
        if not (regel.product and regel.product.is_shipping_fee):
            continue
        idx = index_van[regel.pk]
        al = credited_quantity(factuur, idx)
        if al < int(factuur.line_items[idx]["quantity"]):
            correcties.append({"line_index": idx, "new_quantity": al})
    return correcties


def _plan_terugbetaalmail(retour: Retour, creditfactuur: Invoice) -> None:
    """PDF nu maken (de mail-worker leest media alleen), dan de mail in de wachtrij."""
    from orders.services.invoice_email import _ensure_pdf
    from orders.services.retour_mail import plan_retourmail

    try:
        _ensure_pdf(creditfactuur)
    except Exception:
        logger.exception("retour_creditfactuur_pdf_mislukt", extra={"retour_id": retour.pk})
    plan_retourmail(retour, "retour_terugbetaald")


def _creditfactuur_van(retour: Retour, factuur: Invoice, reden: str) -> Invoice | None:
    """De creditfactuur die een eerdere poging voor deze retour al maakte, als die er is."""
    gevonden: Invoice | None = (
        Invoice.objects.for_tenant(retour.tenant)
        .filter(credit_for=factuur, is_credit_note=True, correction_reason=reden)
        .order_by("created_at")
        .first()
    )
    return gevonden


def _koppel(retour: Retour, creditfactuur: Invoice) -> bool:
    """Koppel de creditfactuur aan de retour (eenmalig) en plan dan de terugbetaalmail.

    Geeft ``True`` als deze aanroep hem koppelde.
    """
    bijgewerkt = Retour.objects.filter(
        tenant=retour.tenant_id, pk=retour.pk, creditfactuur__isnull=True
    ).update(creditfactuur=creditfactuur)
    if bijgewerkt:
        _plan_terugbetaalmail(retour, creditfactuur)
    return bool(bijgewerkt)


def _log_terugbetaald(retour: Retour, creditfactuur: Invoice, actor: Any) -> None:
    log_activity(
        tenant=retour.tenant,
        actor=actor,
        action="webshop_retour_terugbetaald",
        target_type="order",
        target_id=retour.order_id,
        target_label=retour.order.order_number or "",
        changes={"retour_id": retour.pk, "creditfactuur": creditfactuur.invoice_number},
    )


def _neem_over(retour: Retour, creditfactuur: Invoice, actor: Any) -> RetourTerugbetaling:
    """Een eerdere poging maakte de creditfactuur al (timeout, dubbelklik): koppel hem en
    laat ``start_credit_refund`` (idempotent) de terugstorting starten als die nog niet
    liep. Zo klopt de route altijd en wordt er nooit opnieuw gerekend of dubbel betaald.
    """
    from orders.services.credit_refund_service import book_credit_note

    if _koppel(retour, creditfactuur):
        _log_terugbetaald(retour, creditfactuur, actor)
    # De eerste poging kan zijn weggevallen vóór de boekhouding-stap; idempotent.
    book_credit_note(creditfactuur)
    return RetourTerugbetaling(
        creditfactuur, start_credit_refund(creditfactuur, actor=actor), False
    )


def betaal_retour_terug(retour: Retour, actor: Any) -> RetourTerugbetaling | None:
    """Creditfactuur plus terugstorting voor de ontvangen regels; ``None`` als er niets binnen is.

    Buiten een transactie aanroepen (``create_credit_note_with_refund`` doet de Mollie-call
    na zijn eigen transactie). Tweede keer: dezelfde creditfactuur, niets nieuws.
    """
    from orders.services.credit_refund_service import create_credit_note_with_refund

    retour = (
        Retour.objects.for_tenant(retour.tenant)
        .select_related("order", "creditfactuur")
        .get(pk=retour.pk)
    )
    if retour.creditfactuur is not None:
        return RetourTerugbetaling(
            retour.creditfactuur, start_credit_refund(retour.creditfactuur, actor=actor), False
        )
    if retour.status != RetourStatus.ONTVANGEN:
        raise RetourGeweigerd("Terugbetalen kan pas als de retour binnen is.")
    if not any(regel.ontvangen_aantal for regel in retour.regels.all()):
        return None
    reden = f"Retour {retour.pk} bij bestelling {retour.order.order_number}"
    factuur: Invoice | None = None
    try:
        factuur = factuur_voor_retour(retour.order, actor)
        eerder = _creditfactuur_van(retour, factuur, reden)
        if eerder is not None:
            return _neem_over(retour, eerder, actor)
        resultaat = create_credit_note_with_refund(
            factuur, _correcties(factuur, retour), reason=reden, actor=actor
        )
    except InvoiceValidationError as exc:
        # Race: een gelijktijdige poging maakte hem net. Dan overnemen, niet weigeren.
        eerder = _creditfactuur_van(retour, factuur, reden) if factuur is not None else None
        if eerder is not None:
            return _neem_over(retour, eerder, actor)
        raise RetourGeweigerd(f"Terugbetalen lukt niet automatisch: {exc}") from exc
    _koppel(retour, resultaat.credit_note)
    _log_terugbetaald(retour, resultaat.credit_note, actor)
    return RetourTerugbetaling(resultaat.credit_note, resultaat.route, resultaat.is_new)
