"""Aanvullende factuur: wat een klant na de factuur bij een bestelling bestelde.

Een factuur is een bevroren snapshot. Bestelt de klant daarna via de webshop iets bij,
dan staat dat op geen factuur, en omdat de dagomzet bestellingen met een eigen factuur
overslaat, ook nergens in de boeken (KRS-2026-3007, dec 2026). Deze service maakt voor
precies dat verschil een eigen factuur die aan het origineel hangt (``aanvulling_op``).
Zie ``docs/features/aanvullende-factuur.md``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from functools import partial
from typing import TYPE_CHECKING, Any

from django.db import IntegrityError, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from core.exceptions import InvoiceNumberError, InvoiceValidationError
from core.logging import get_logger
from pricing.utils import CENTS

if TYPE_CHECKING:
    from orders.models import Invoice, Order

logger = get_logger(__name__)

Sleutel = tuple[Any, str, str]
LINK_BRON = "aanvulling_betaallink"


@dataclass(frozen=True)
class Verschil:
    """Regels die meer besteld zijn dan gefactureerd, met het origineel erbij."""

    origineel: Invoice
    regels: list[dict[str, Any]]


def _sleutel(item: dict[str, Any]) -> Sleutel:
    """Zelfde product, naam (incl. variant/opties) en klanttekst = zelfde regel.

    Bewust zonder prijs: een prijswijziging na de factuur mag een bestaande regel niet
    als nieuw laten tellen (dan zou alles opnieuw gefactureerd worden).
    """
    return (
        item.get("product_id"),
        str(item.get("product_name") or ""),
        str(item.get("custom_text") or ""),
    )


def _gefactureerd(origineel: Invoice) -> tuple[dict[Sleutel, int], dict[Sleutel, dict[str, Any]]]:
    """Aantallen per regel op het origineel plus eerdere aanvullingen, min klantverlagingen.

    Credits van de bakker tellen niet mee (die gaan over levering, niet over wat besteld
    is); de automatische credits bij een klantverlaging wel (``bij_klantverlaging``).
    Plus per regel het eerst gefactureerde snapshot-item: de prijs waartegen een regel
    die eraf gaat wordt verrekend (wat gefactureerd is, niet de prijs van vandaag).
    """
    from orders.models import Invoice

    aantallen: dict[Sleutel, int] = {}
    prijs: dict[Sleutel, dict[str, Any]] = {}
    facturen = [origineel, *origineel.aanvullingen.order_by("pk")]
    for factuur in facturen:
        for item in factuur.line_items or []:
            if item.get("type") == "order_header":
                continue
            sleutel = _sleutel(item)
            aantal = int(item.get("quantity") or 0)
            aantallen[sleutel] = aantallen.get(sleutel, 0) + aantal
            if aantal > 0:
                prijs.setdefault(sleutel, item)
    per_pk = {f.pk: f for f in facturen}
    credits = Invoice.objects.filter(
        tenant_id=origineel.tenant_id,
        is_credit_note=True,
        bij_klantverlaging=True,
        credit_for_id__in=list(per_pk),
    )
    for credit in credits:
        regels = per_pk[credit.credit_for_id].line_items or []
        for item in credit.line_items or []:
            idx = item.get("credit_line_index")
            if idx is None or not 0 <= idx < len(regels):
                continue
            sleutel = _sleutel(regels[idx])
            aantallen[sleutel] = aantallen.get(sleutel, 0) + int(item.get("quantity") or 0)
    return aantallen, prijs


def _naar_rato(item: dict[str, Any], extra: int) -> dict[str, Any]:
    """Kopie van een snapshot-regel voor ``extra`` stuks, bedragen naar rato op centen.

    Het incl-bedrag wordt eerst afgerond en de btw is het restant, zodat excl + btw
    altijd optelt tot wat de klant voor die stuks betaalt.
    """
    aantal = int(item["quantity"])
    excl = Decimal(item["line_total"])
    btw = Decimal(item["line_tax"])
    nieuw_excl = (excl * extra / aantal).quantize(CENTS)
    nieuw_incl = ((excl + btw) * extra / aantal).quantize(CENTS)
    from promotions.services.readside import credit_promo_fields

    regel = {k: v for k, v in item.items() if k not in ("promo_code", "promo_discount")}
    # Kortingsdeel naar rato van de stuks, zoals bij een creditregel (koude blik LAAG 5).
    regel.update(credit_promo_fields(item, abs(extra), aantal))
    regel["quantity"] = extra
    regel["line_total"] = str(nieuw_excl)
    regel["line_tax"] = str(nieuw_incl - nieuw_excl)
    return regel


def _weiger(order: Order, origineel: Invoice) -> None:
    """Fail-closed: alleen een gewone losse factuur voor één bestelling krijgt aanvullingen."""
    nummer = order.order_number or str(order.pk)
    if origineel.is_credit_note:
        raise InvoiceValidationError(f"{nummer}: de factuur is een creditfactuur")
    if origineel.aanvulling_op_id is not None:
        raise InvoiceValidationError(f"{nummer}: de factuur is zelf een aanvulling")
    if origineel.via_dagomzet:
        raise InvoiceValidationError(f"{nummer}: kopiebon, de omzet loopt via de dagomzet")
    if (order.payment_method or "") == "on_account":
        raise InvoiceValidationError(f"{nummer}: op rekening, dit gaat via de verzamelfactuur")
    if order.is_split_parent or order.split_parent_id is not None:
        raise InvoiceValidationError(f"{nummer}: gesplitste bestelling")
    if origineel.orders.exclude(pk=order.pk).exists():
        raise InvoiceValidationError(f"{nummer}: de factuur dekt meer bestellingen")


@dataclass(frozen=True)
class Vergelijking:
    """Besteld tegen gefactureerd: stuks verschil per regel en het nettobedrag ervan."""

    origineel: Invoice
    stuks: dict[Sleutel, int]
    regels: list[dict[str, Any]]
    netto: Decimal


def te_factureren_verschil(order: Order) -> Verschil | None:
    """Wat is er sinds de factuur (en eerdere aanvullingen) aan ``order`` bijgekomen?

    Elke regel die meer of minder is dan gefactureerd komt erop: erbij tegen de prijs van
    nu, eraf (als min-regel) tegen de gefactureerde prijs. Zo is het totaal precies het
    nettoverschil: een ruil van 2 broden naar 1 brood + 1 stol factureert alleen wat de
    klant bijbetaalt (koude blik 19 dec 2026, de productowner 1a). ``None`` als er niets veranderde
    of het totaal niet omhoog ging; een verlaging maakt nooit een factuur (die krijgt een
    creditfactuur, ``verlaging_credit``). Raises ``InvoiceValidationError`` als de
    bestelling geen aanvulling mag krijgen (``_weiger``).
    """
    vergelijking = vergelijk(order)
    if vergelijking is None or not vergelijking.regels or vergelijking.netto <= 0:
        return None
    return Verschil(origineel=vergelijking.origineel, regels=vergelijking.regels)


def vergelijk(order: Order) -> Vergelijking | None:
    """Besteld tegen gefactureerd voor ``order``; ``None`` zonder factuur. Zie ``_weiger``."""
    from orders.models import Invoice
    from orders.services.invoice_service import _build_line_items_snapshot

    if order.invoice_id is None:
        return None
    origineel = Invoice.objects.get(pk=order.invoice_id, tenant_id=order.tenant_id)
    _weiger(order, origineel)
    al, prijs = _gefactureerd(origineel)
    nu: dict[Sleutel, int] = {}
    item_nu: dict[Sleutel, dict[str, Any]] = {}
    for item in _build_line_items_snapshot([order]):
        sleutel = _sleutel(item)
        nu[sleutel] = nu.get(sleutel, 0) + int(item["quantity"])
        item_nu.setdefault(sleutel, item)
    regels: list[dict[str, Any]] = []
    stuks: dict[Sleutel, int] = {}
    for sleutel in [*item_nu, *(k for k in al if k not in item_nu)]:
        verschil = nu.get(sleutel, 0) - al.get(sleutel, 0)
        if verschil > 0:
            regels.append(_naar_rato(item_nu[sleutel], verschil))
        elif verschil < 0 and sleutel in prijs:
            regels.append(_naar_rato(prijs[sleutel], verschil))
        else:
            continue
        stuks[sleutel] = verschil
    netto = sum((Decimal(r["line_total"]) + Decimal(r["line_tax"]) for r in regels), Decimal("0"))
    return Vergelijking(origineel=origineel, stuks=stuks, regels=regels, netto=netto)


def vrij_bedrag(order: Order, origineel: Invoice, behalve_pk: int | None = None) -> Decimal:
    """Geld op de bestelling dat nog niet door een betaalde factuur gedekt is.

    Alles wat binnen is (betalingen op de bestelling en op het origineel en zijn
    aanvullingen zelf) min het origineel en de al betaalde aanvullingen. Wat overblijft
    dekt een nieuwe aanvulling: de iDEAL-bijbetaling bij de wijziging, of geld dat later
    aan de toonbank binnenkwam. Credits (en terugstortingen via een credit) blijven buiten beide kanten.
    """
    from payments.models import Payment, Refund

    facturen = [origineel.pk, *origineel.aanvullingen.values_list("pk", flat=True)]
    # tenant-unscoped: gescoopt via de tenant-gebonden order en facturen
    betalingen = Payment.objects.filter(status="paid").filter(
        Q(order_id=order.pk) | Q(invoice_id__in=facturen)
    )
    binnen = betalingen.aggregate(som=Sum("amount"))["som"] or Decimal("0")
    # Losse terugstortingen gaan eraf; die via een creditfactuur niet (de credit telt ook
    # niet mee), dezelfde regel als ``factuur_saldo`` (koude blik LAAG 6).
    terug = Refund.objects.filter(payment__in=betalingen, credit_note__isnull=True).exclude(
        status__in=("failed", "canceled")
    ).aggregate(som=Sum("amount"))["som"] or Decimal("0")
    binnen -= terug
    betaald_qs = origineel.aanvullingen.filter(is_paid=True)
    if behalve_pk is not None:
        betaald_qs = betaald_qs.exclude(pk=behalve_pk)
    gedekt = betaald_qs.aggregate(som=Sum("total_incl_vat"))["som"] or Decimal("0")
    return binnen - origineel.total_incl_vat - gedekt


def _boekbaar(order: Order, origineel: Invoice) -> bool:
    """Heeft elke betaling sinds de factuur een Mollie- of bitcoinkenmerk voor de boeking?"""
    from payments.models import Payment

    zonder_mollie = Q(mollie_payment_id__isnull=True) | Q(mollie_payment_id="")
    zonder_btc = Q(btcpay_invoice_id__isnull=True) | Q(btcpay_invoice_id="")
    # tenant-unscoped: gescoopt via de tenant-gebonden order
    return not Payment.objects.filter(
        zonder_mollie & zonder_btc,
        order_id=order.pk,
        status="paid",
        paid_at__gte=origineel.created_at,
    ).exists()


def _zet_betaald(factuur: Invoice, order: Order, origineel: Invoice) -> None:
    from orders.services.accounting_payment_sync import flag_payment_pending

    factuur.is_paid = True
    factuur.paid_at = timezone.now()
    factuur.save(update_fields=["is_paid", "paid_at"])
    if _boekbaar(order, origineel):
        flag_payment_pending(factuur)


def markeer_aanvulling_voldaan(factuur: Invoice) -> bool:
    """Open aanvulling op betaald zetten als er intussen genoeg geld binnen is.

    Voor de herinneringsrun: een klant die de bijbestelling aan de toonbank betaalde,
    krijgt zo geen herinnering. Returnt of de factuur nu betaald is.
    """
    # audit: geen gebruikersactie - controle van de herinneringsrun
    from orders.services.factuur_orders import factuur_orders

    if factuur.is_paid or factuur.aanvulling_op is None:
        return False
    orders = factuur_orders(factuur)
    if len(orders) != 1:
        return False
    if (
        vrij_bedrag(orders[0], factuur.aanvulling_op, behalve_pk=factuur.pk)
        < factuur.total_incl_vat
    ):
        return False
    _zet_betaald(factuur, orders[0], factuur.aanvulling_op)
    return True


def maak_aanvullende_factuur(order: Order) -> Invoice | None:
    """Maak de aanvullende factuur voor het verschil, of ``None`` als er niets bij kwam.

    Idempotent: binnen de lock op het origineel wordt het verschil opnieuw bepaald, dus een
    tweede aanroep voor dezelfde wijziging vindt geen verschil meer.
    """
    from branding.models import BrandKit
    from orders.models import Invoice
    from orders.services.invoice_service import (
        _build_vat_breakdown,
        _calculate_totals,
        _plan_betaallink,
        generate_invoice_number,
    )
    from orders.services.vat_mode import order_prices_include_vat

    with transaction.atomic():
        if order.invoice_id is None:
            return None
        Invoice.objects.select_for_update().get(pk=order.invoice_id, tenant_id=order.tenant_id)
        verschil = te_factureren_verschil(order)
        if verschil is None:
            return None
        origineel = verschil.origineel
        incl = order_prices_include_vat(order)
        excl_tot, btw_tot, incl_tot = _calculate_totals(verschil.regels, prices_include_vat=incl)
        if incl_tot <= 0:
            return None
        vandaag = date.today()
        termijn = order.payment_term_days
        if termijn is None:
            termijn = BrandKit.load(order.tenant).invoice_payment_terms_days
        factuur = _maak_met_nummer(
            order,
            generate_invoice_number,
            {
                "tenant_id": order.tenant_id,
                "invoice_date": vandaag,
                "due_date": vandaag + timedelta(days=termijn),
                "total_excl_vat": excl_tot,
                "total_vat": btw_tot,
                "total_incl_vat": incl_tot,
                "line_items": verschil.regels,
                "vat_breakdown": _build_vat_breakdown(verschil.regels, prices_include_vat=incl),
                "recipient_snapshot": origineel.recipient_snapshot,
                "language": origineel.language,
                "aanvulling_op": origineel,
            },
        )
        if vrij_bedrag(order, origineel, behalve_pk=factuur.pk) >= incl_tot:
            _zet_betaald(factuur, order, origineel)
    from core.services.activity_log import log_activity

    log_activity(
        tenant=order.tenant,
        actor=None,
        action="invoice_created",
        target_type="invoice",
        target_id=factuur.pk,
        target_label=factuur.invoice_number,
        changes={
            "bron": "aanvulling",
            "order": order.order_number,
            "aanvulling_op": origineel.invoice_number,
            "total_incl_vat": str(factuur.total_incl_vat),
        },
    )
    logger.info(
        "aanvullende_factuur_gemaakt",
        order_number=order.order_number,
        invoice_number=factuur.invoice_number,
        origineel=origineel.invoice_number,
        total_incl_vat=str(factuur.total_incl_vat),
        is_paid=factuur.is_paid,
    )
    _plan_betaallink(factuur)
    return factuur


def _maak_met_nummer(order: Order, nummer_fn: Any, velden: dict[str, Any]) -> Invoice:
    """Factuur aanmaken met het volgende nummer; opnieuw bij een bezet nummer (zoals de engine)."""
    from orders.models import Invoice

    pogingen = 10
    for poging in range(pogingen):
        nummer = nummer_fn(order.tenant)
        try:
            with transaction.atomic():
                return Invoice.objects.create(invoice_number=nummer, **velden)
        except IntegrityError as exc:
            if poging == pogingen - 1:
                raise InvoiceNumberError(
                    f"Factuurnummer bezet na {pogingen} pogingen",
                    details={"tenant_id": order.tenant_id, "last_tried": nummer},
                ) from exc
    raise InvoiceNumberError("Geen factuurnummer")  # pragma: no cover


def plan_aanvulling(order: Order) -> None:
    """Na de commit van een klantwijziging op een gefactureerde bestelling: ``na_klantwijziging``."""
    if order.invoice_id is not None:
        order_pk, tenant_id = order.pk, order.tenant_id
        transaction.on_commit(lambda: na_klantwijziging(order_pk, tenant_id))


def na_klantwijziging(order_pk: int, tenant_id: int) -> Invoice | None:
    """Na een doorgevoerde klantwijziging: aanvulling maken, mailen en boeken.

    Draait als ``transaction.on_commit`` vanuit ``update_order_lines_for_customer``. Een
    fout breekt de wijziging nooit (die staat al); de bakker krijgt dan een melding zodat
    het geld niet stil buiten de boeken blijft.
    """
    # audit: geen gebruikersactie - vervolg op de klantwijziging; maak_aanvullende_factuur logt
    from orders.models import Order

    order = (
        Order.objects.select_related("tenant", "invoice")
        .filter(pk=order_pk, tenant_id=tenant_id)
        .first()
    )
    if order is None or order.invoice is None or order.invoice.via_dagomzet:
        return None
    try:
        factuur = maak_aanvullende_factuur(order)
    except Exception as exc:
        logger.exception("aanvullende_factuur_mislukt", order_number=order.order_number)
        _meld_bakker(order, str(exc))
        return None
    if factuur is not None:
        verstuur_en_boek(factuur)
        return factuur
    from orders.services.verlaging_credit import crediteer_verlaging

    crediteer_verlaging(order)
    return None


def verstuur_en_boek(factuur: Invoice) -> None:
    """Mail met e-mailadres (de mail zet ook de boeking in gang), anders alleen boeken."""
    from orders.services.accounting_sync import sync_or_queue_invoice
    from orders.services.invoice_autosend import has_billing_email
    from orders.services.invoice_email import send_invoice_email

    try:
        if has_billing_email(factuur) and send_invoice_email(factuur):
            return
        sync_or_queue_invoice(factuur)
    except Exception:
        logger.exception("aanvullende_factuur_versturen_mislukt", invoice=factuur.invoice_number)


def _meld_bakker(order: Order, reden: str) -> None:
    """Eén open melding per bestelling: de bijbestelling staat nog op geen factuur."""
    meld(
        order,
        "aanvullende_factuur_mislukt",
        f"Bijbestelling niet gefactureerd ({order.order_number})",
        f"De klant bestelde bij op {order.order_number}, waar al een factuur van is. "
        f"De aanvullende factuur kon niet automatisch worden gemaakt: {reden}. "
        "Maak de factuur zelf of neem contact op met de klant.",
    )


def meld(order: Order, soort: str, titel: str, bericht: str) -> None:
    """Bakker-melding bij de bestelling; één open melding per soort en bestelling."""
    from alerts.models import Alert

    if Alert.objects.filter(
        tenant=order.tenant,
        alert_type=soort,
        related_object_type="order",
        related_object_id=order.pk,
        is_read=False,
    ).exists():
        return
    Alert.objects.create(
        tenant=order.tenant,
        alert_type=soort,
        title=titel,
        message=bericht,
        link=f"/orders/{order.pk}/",
        related_object_type="order",
        related_object_id=order.pk,
    )


def registreer_linkbetaling(factuur: Invoice) -> None:
    """Betaalde betaallink van een aanvulling als betaling op die factuur vastleggen.

    Zonder deze rij bestaat het geld alleen als ``is_paid``; de kassa (openstaand saldo)
    en ``vrij_bedrag`` zien het dan niet en innen het bijbedrag nog eens (koude blik
    19 dec 2026, HOOG 2). Idempotent: één rij per aanvulling.
    """
    # audit: geen gebruikersactie - vervolg op de Mollie-webhook van de betaallink
    from payments.models import Payment

    if factuur.aanvulling_op_id is None:
        return
    # tenant-unscoped: gescoopt via de tenant-gebonden factuur
    if Payment.objects.filter(invoice_id=factuur.pk, metadata__bron=LINK_BRON).exists():
        return
    Payment.objects.create(
        invoice=factuur,
        amount=factuur.total_incl_vat,
        status="paid",
        method="mollie",
        paid_at=factuur.paid_at or timezone.now(),
        metadata={"bron": LINK_BRON, "payment_link": factuur.mollie_payment_link_id or ""},
    )


def aanvulling_betaald(order: Order) -> Decimal:
    """Geld dat rechtstreeks op de aanvullingen van deze bestelling binnenkwam (link, bitcoin)."""
    from payments.models import Payment

    if order.invoice_id is None:
        return Decimal("0")
    # Vooraf geladen (orderlijst: ``invoice__aanvullingen__payments``): geen query per order.
    factuur = order._state.fields_cache.get("invoice")
    if factuur is not None and "aanvullingen" in getattr(factuur, "_prefetched_objects_cache", {}):
        return sum(
            (
                p.amount
                for a in factuur.aanvullingen.all()
                for p in a.payments.all()
                if p.status == "paid"
            ),
            Decimal("0"),
        )
    # tenant-unscoped: gescoopt via de tenant-gebonden order en zijn factuur
    som = Payment.objects.filter(
        invoice__aanvulling_op_id=order.invoice_id, status="paid"
    ).aggregate(som=Sum("amount"))["som"]
    return som or Decimal("0")


def na_statuswissel(order: Order, nieuwe_status: str) -> None:
    """Haak uit ``OrderStatusService``: bij afgehaald de gedekte aanvullingen sluiten."""
    if nieuwe_status == "completed" and order.invoice_id is not None:
        sluit_gedekte_aanvullingen(order)


def sluit_gedekte_aanvullingen(order: Order) -> list[Invoice]:
    """Bij afhalen: open aanvullingen die nu door geld gedekt zijn op betaald, link intrekken.

    De klant betaalde het bijbedrag aan de kassa; de betaallink mag dan niet meer
    betaalbaar zijn (productowner 2b, 19 dec 2026). Lukt het intrekken niet, dan een melding.
    """
    # audit: geen gebruikersactie - vervolg op afhalen aan de kassa
    origineel = order.invoice
    if origineel is None:
        return []
    gesloten: list[Invoice] = []
    for factuur in origineel.aanvullingen.filter(is_paid=False).order_by("pk"):
        try:
            voldaan = markeer_aanvulling_voldaan(factuur)
        except Exception:
            logger.exception("aanvulling_sluiten_mislukt", invoice=factuur.invoice_number)
            continue
        if voldaan:
            gesloten.append(factuur)
            _boek_kassabetaling(factuur, order)
            if factuur.mollie_payment_link_id:
                transaction.on_commit(partial(_trek_link_in, factuur.pk, order.tenant_id))
    return gesloten


def _boek_kassabetaling(factuur: Invoice, order: Order) -> None:
    """Hang de kassabetaling die deze aanvulling dekte aan de factuur, voor de boekhouding.

    Een bijbedrag aan de kassa wordt een betaling op de bestelling; die vindt geen pakket
    (Moneybird, Exact, SnelStart) en de dagomzet slaat een gefactureerde bestelling over.
    Op de aanvulling, met bron ``kassa_factuur``, boekt ``record_receipts`` hem als
    kassa-ontvangst, zoals bij "factuur betalen" aan de kassa (koude blik 19 dec, MIDDEL 7).
    Geen betaling van precies dit bedrag: de bakker krijgt een melding.
    """
    from orders.services.accounting_payment_sync import flag_payment_pending
    from orders.services.factuur_orders import toegerekende_betalingen
    from payments.models import Payment

    if factuur.payments.filter(status="paid").exists() or any(
        p.mollie_payment_id for p in toegerekende_betalingen(factuur)
    ):
        return  # link, bitcoin of iDEAL-bijbetaling: de boeking vindt die al
    origineel = factuur.aanvulling_op
    assert origineel is not None
    # tenant-unscoped: gescoopt via de tenant-gebonden order
    kassa = (
        Payment.objects.filter(
            order_id=order.pk,
            status="paid",
            method__in=("contant", "pin"),
            purpose=Payment.PURPOSE_ORDER,
            amount=factuur.total_incl_vat,
            paid_at__gte=origineel.created_at,
        )
        .order_by("-paid_at", "-pk")
        .first()
    )
    if kassa is None:
        _meld_bakker(
            order,
            f"{factuur.invoice_number} is aan de kassa betaald, maar niet met één betaling van "
            "precies dit bedrag; boek de ontvangst zelf in de boekhouding",
        )
        return
    kassa.order = None
    kassa.invoice = factuur
    kassa.metadata = {**(kassa.metadata or {}), "bron": "kassa_factuur", "van_order": order.pk}
    kassa.save(update_fields=["order", "invoice", "metadata"])
    flag_payment_pending(factuur)


def _trek_link_in(factuur_pk: int, tenant_id: int) -> None:
    from orders.models import Invoice

    factuur = (
        Invoice.objects.select_related("tenant").filter(pk=factuur_pk, tenant_id=tenant_id).first()
    )
    if factuur is None or not factuur.mollie_payment_link_id:
        return
    try:
        _archiveer_link(factuur)
    except Exception as exc:
        logger.exception("aanvulling_link_intrekken_mislukt", invoice=factuur.invoice_number)
        orders = list(factuur.aanvulling_op.orders.all()) if factuur.aanvulling_op else []
        if orders:
            _meld_bakker(
                orders[0],
                f"de betaallink van {factuur.invoice_number} kon niet worden ingetrokken "
                f"({exc}); de klant betaalde al aan de kassa, let op dubbele betaling",
            )


def _archiveer_link(factuur: Invoice) -> None:
    """Archiveer de Mollie-betaallink (zelfde rauwe PATCH als bij de order-betaallink)."""
    from mollie.api.client import Client as MollieClient

    from orders.services.order_payment_link_opnieuw import _archiveer, _oude_link_betaald

    sleutel = getattr(factuur.tenant, "mollie_api_key", "") or ""
    if not sleutel:
        raise RuntimeError("geen Mollie-sleutel")
    client = MollieClient()
    client.set_api_key(sleutel)
    link_id = str(factuur.mollie_payment_link_id)
    if _oude_link_betaald(client, link_id):
        raise RuntimeError("de link is intussen ook betaald")
    _archiveer(client, link_id)
