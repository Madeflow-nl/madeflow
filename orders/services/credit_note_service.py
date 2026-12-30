"""
Credit note service for creating credit invoices based on quantity corrections.

Public API:
- create_credit_note(): validate corrections, build negative snapshots, create Invoice
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

from django.db import IntegrityError, transaction
from django.db.models import Sum

from core.exceptions import InvoiceNumberError, InvoiceValidationError
from core.logging import get_logger
from orders.services.factuur_orders import factuur_orders
from pricing.utils import CENTS

if TYPE_CHECKING:
    from orders.models import Invoice

logger = get_logger(__name__)

#: Zelfde creditfactuur binnen dit venster = dubbel ingediend (verloren antwoord,
#: tweede tabblad), geen nieuwe correctie.
DUPLICATE_WINDOW = timedelta(minutes=2)


class DuplicateCreditNoteError(InvoiceValidationError):
    """Precies deze creditfactuur is net al gemaakt; ``existing`` is die creditfactuur."""

    def __init__(self, existing: Invoice) -> None:
        super().__init__(
            "Deze creditfactuur is net al aangemaakt.", invoice_number=existing.invoice_number
        )
        self.existing = existing


def create_credit_note(
    original_invoice: Invoice,
    corrections: list[dict[str, int]],
    reason: str = "",
) -> Invoice:
    """
    Maak een creditfactuur aan op basis van gecorrigeerde hoeveelheden.

    Parameters:
        original_invoice: de originele factuur
        corrections: lijst van {"line_index": int, "new_quantity": int}
        reason: reden voor de creditfactuur

    Returns:
        Nieuwe Invoice instance (is_credit_note=True)

    Raises:
        InvoiceValidationError: bij validatiefouten
    """
    from orders.models import Invoice
    from orders.services.invoice_service import generate_credit_note_number

    with transaction.atomic():
        # Row-lock op het origineel: twee gelijktijdige creditfacturen serialiseren,
        # zodat de som-check hieronder niet allebei slaagt. De snapshot pas ná de lock:
        # het restbedrag van een regel hangt af van eerdere creditfacturen.
        Invoice.objects.select_for_update().filter(
            pk=original_invoice.pk, tenant_id=original_invoice.tenant_id
        ).first()
        credit_line_items, credit_vat_breakdown, totals = _credit_snapshot(
            original_invoice, corrections
        )
        total_excl_vat, total_vat, total_incl_vat = totals
        _reject_duplicate(original_invoice, credit_line_items, reason)
        _validate_cumulative_total(original_invoice, total_incl_vat)
        _validate_cumulative_lines(original_invoice, corrections)
        max_create_retries = 10
        for create_attempt in range(max_create_retries):
            credit_number = generate_credit_note_number(original_invoice.tenant)
            try:
                with transaction.atomic():
                    credit_note = Invoice.objects.create(
                        invoice_number=credit_number,
                        tenant=original_invoice.tenant,
                        invoice_date=date.today(),
                        due_date=date.today(),
                        is_credit_note=True,
                        credit_for=original_invoice,
                        correction_reason=reason,
                        # Kopiebon blijft kopiebon: de retour loopt via de dagomzet.
                        via_dagomzet=original_invoice.via_dagomzet,
                        accounting_sync_status=(
                            "via_dagomzet" if original_invoice.via_dagomzet else "skipped"
                        ),
                        total_excl_vat=total_excl_vat,
                        total_vat=total_vat,
                        total_incl_vat=total_incl_vat,
                        line_items=credit_line_items,
                        vat_breakdown=credit_vat_breakdown,
                        recipient_snapshot=original_invoice.recipient_snapshot,
                        # Documenttaal van de oorspronkelijke factuur, nooit de huidige
                        # klantvoorkeur (COMMIT_64).
                        language=original_invoice.language,
                    )
                break
            except IntegrityError as exc:
                if create_attempt == max_create_retries - 1:
                    raise InvoiceNumberError(
                        f"Creditnummer bezet na {max_create_retries} pogingen",
                        details={
                            "tenant_id": original_invoice.tenant_id,
                            "last_tried": credit_number,
                        },
                    ) from exc
                logger.warning(
                    "credit_number_collision_retry",
                    credit_number=credit_number,
                    attempt=create_attempt + 1,
                )
                continue

    logger.info(
        "credit_note_created",
        credit_note_number=credit_note.invoice_number,
        credit_note_id=credit_note.id,
        original_number=original_invoice.invoice_number,
        original_id=original_invoice.id,
        corrections=corrections,
        total_incl_vat=str(total_incl_vat),
    )

    # Genereer PDF direct (credit notes hebben geen draft-fase)
    _generate_and_store_pdf(credit_note)

    return credit_note


def preview_credit_note_total(
    original_invoice: Invoice, corrections: list[dict[str, int]]
) -> Decimal:
    """Bedrag incl. btw dat deze correcties zouden crediteren, zonder iets op te slaan.

    Contract: dezelfde validatie en berekening als ``create_credit_note`` (per tarief,
    in de btw-stand van de order), zodat het formulier vooraf exact het bedrag en de
    route toont die bij aanmaken gebeuren. ``InvoiceValidationError`` bij ongeldige
    correcties.
    """
    _lines, _breakdown, totals = _credit_snapshot(original_invoice, corrections)
    return totals[2]


def _credit_snapshot(
    original_invoice: Invoice, corrections: list[dict[str, int]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], tuple[Decimal, Decimal, Decimal]]:
    """Valideer en bouw de negatieve regels, btw-opbouw en totalen van een creditfactuur."""
    from orders.services.invoice_service import _build_vat_breakdown, _calculate_totals
    from orders.services.vat_mode import order_prices_include_vat

    _validate_original(original_invoice)
    _validate_corrections(corrections, original_invoice.line_items)
    credit_line_items = _build_credit_line_items(
        original_invoice.line_items, corrections, _earlier_credits(original_invoice)
    )
    if not credit_line_items:
        raise InvoiceValidationError(
            "Geen geldige regels om te crediteren na parsing",
            invoice_number=original_invoice.invoice_number,
        )
    # Breakdown + totalen via dezelfde per-tarief-helpers als de factuur, in de
    # stand van de oorspronkelijke order. Daardoor is een volledige creditnota
    # precies de negatieve factuur (zelfde methode + stand over dezelfde regels).
    orders = factuur_orders(original_invoice)
    order = orders[0] if orders else None
    prices_include_vat = order_prices_include_vat(order) if order is not None else False
    breakdown = _build_vat_breakdown(credit_line_items, prices_include_vat=prices_include_vat)
    totals = _calculate_totals(credit_line_items, prices_include_vat=prices_include_vat)
    return credit_line_items, breakdown, totals


# ============================================================
# Validatie
# ============================================================


def _validate_original(invoice: Invoice) -> None:
    """Valideer dat de originele factuur geschikt is voor creditering."""
    if invoice.is_credit_note:
        raise InvoiceValidationError(
            "Kan geen creditfactuur aanmaken op een creditfactuur",
            invoice_number=invoice.invoice_number,
        )

    # Ook een betaalde factuur: een creditfactuur betekent geld terug
    # (docs/features/creditfactuur-terugstorten.md).
    allowed_statuses = ("sent", "overdue", "paid")
    if invoice.status not in allowed_statuses:
        raise InvoiceValidationError(
            f"Factuur heeft status '{invoice.status}', "
            f"alleen {', '.join(allowed_statuses)} zijn toegestaan",
            invoice_number=invoice.invoice_number,
        )


def _reject_duplicate(
    original: Invoice, credit_line_items: list[dict[str, Any]], reason: str
) -> None:
    """Fail-closed tegen dubbel indienen: zelfde regels, stuks en reden, net gemaakt.

    Vergelijkt welke regels hoeveel stuks gecrediteerd worden, niet de bedragen: het
    restbedrag van een regel hangt af van eerdere creditfacturen, dus een tweede,
    identieke indiening kan een cent anders uitkomen en mag dan niet als nieuw gelden.
    """
    from django.utils import timezone

    from orders.models import Invoice

    recent = Invoice.objects.filter(
        tenant_id=original.tenant_id,
        credit_for=original,
        is_credit_note=True,
        correction_reason=reason,
        created_at__gte=timezone.now() - DUPLICATE_WINDOW,
    ).order_by("-created_at")
    nieuw = _correctie_sleutel(credit_line_items)
    for credit in recent:
        if _correctie_sleutel(credit.line_items or []) == nieuw:
            raise DuplicateCreditNoteError(credit)


def _correctie_sleutel(items: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    """Welke regels hoeveel stuks: (regelindex, productnaam, stuks), gesorteerd."""
    return sorted(
        (item.get("credit_line_index"), item.get("product_name"), int(item.get("quantity", 0)))
        for item in items
    )


def _validate_cumulative_total(original: Invoice, new_total_incl_vat: Decimal) -> None:
    """Alle creditfacturen samen nooit meer dan het bedrag van de originele factuur.

    Elke correctie wordt tegen de originele regels getoetst; zonder deze som-check
    kon een tweede creditfactuur op dezelfde regels nog eens hetzelfde terugboeken.
    Nu er echt geld teruggaat is dat geld dat de bakker kwijt is.
    """
    from orders.models import Invoice

    credits = Invoice.objects.filter(
        tenant_id=original.tenant_id, credit_for=original, is_credit_note=True
    )
    earlier = credits.aggregate(total=Sum("total_incl_vat"))["total"] or Decimal("0")
    # Elke deel-credit rondt los af op centen: 1 cent speling per creditfactuur, anders
    # is het laatste deel van een regel (3 x 1/3) niet meer te crediteren.
    rounding = Decimal("0.01") * (credits.count() + 1)
    if abs(earlier) + abs(new_total_incl_vat) > original.total_incl_vat + rounding:
        raise InvoiceValidationError(
            "Samen met eerdere creditfacturen is dit meer dan het factuurbedrag.",
            invoice_number=original.invoice_number,
        )


def credited_quantity(original: Invoice, line_index: int) -> int:
    """Hoeveel stuks van factuurregel ``line_index`` eerdere creditfacturen al crediteerden.

    Oudere creditregels zonder ``credit_line_index`` tellen bij één regel (zie
    ``_oude_regel_index``). Eén bron
    voor de cumulatieve controle hieronder en voor wie vooraf wil weten wat er nog kan
    (bv. de verzendkosten bij een retour van de hele bestelling).
    """
    return _earlier_credits(original).get(line_index, _NIETS)[0]


_NIETS: tuple[int, Decimal, Decimal] = (0, Decimal("0"), Decimal("0"))


def _earlier_credits(original: Invoice) -> dict[int, tuple[int, Decimal, Decimal]]:
    """Per factuurregel wat eerdere creditfacturen al crediteerden: (stuks, bedrag, btw).

    Bedragen positief. Elke creditregel telt bij precies één factuurregel: die van zijn
    ``credit_line_index``, of bij een oudere regel zonder index de regel die erbij hoort
    (``_oude_regel_index``). Vroeger telde zo'n oude regel bij elke regel met dezelfde
    productnaam, waardoor een tweede regel met die naam niet meer te crediteren was.
    """
    from orders.models import Invoice

    earlier = [
        item
        for items in Invoice.objects.filter(
            tenant_id=original.tenant_id, credit_for=original, is_credit_note=True
        ).values_list("line_items", flat=True)
        for item in (items or [])
    ]
    uitkomst: dict[int, tuple[int, Decimal, Decimal]] = {}
    oud = []
    for item in earlier:
        if "credit_line_index" in item:
            _tel_op(uitkomst, item["credit_line_index"], item)
        else:
            oud.append(item)
    for item in oud:
        idx = _oude_regel_index(original.line_items, item, uitkomst)
        if idx is not None:
            _tel_op(uitkomst, idx, item)
    return uitkomst


def _tel_op(
    uitkomst: dict[int, tuple[int, Decimal, Decimal]], idx: int, item: dict[str, Any]
) -> None:
    stuks, bedrag, btw = uitkomst.get(idx, _NIETS)
    uitkomst[idx] = (
        stuks - int(item.get("quantity", 0)),
        bedrag - Decimal(str(item.get("line_total", "0"))),
        btw - Decimal(str(item.get("line_tax", "0"))),
    )


def _oude_regel_index(
    lines: list[dict[str, Any]],
    item: dict[str, Any],
    al: dict[int, tuple[int, Decimal, Decimal]],
) -> int | None:
    """Bij welke factuurregel hoort een oude creditregel zonder ``credit_line_index``?

    Zelfde productnaam en de stuks passen er nog in (twee oude credits op twee gelijke
    regels landen zo niet allebei op de eerste); daarbinnen bij voorkeur hetzelfde bedrag,
    dan hetzelfde aantal, dan de eerste. Past het nergens: de eerste met die naam (de
    cumulatieve check weigert dan, fail-closed).
    """
    naam = item.get("product_name")
    stuks = -int(item.get("quantity", 0))
    bedrag = -Decimal(str(item.get("line_total", "0")))
    kandidaten = [
        idx
        for idx, line in enumerate(lines)
        if line.get("type") != "order_header" and line.get("product_name") == naam
    ]
    ruimte = [
        i for i in kandidaten if int(lines[i].get("quantity", 0)) - al.get(i, _NIETS)[0] >= stuks
    ]
    for idx in ruimte:
        if Decimal(str(lines[idx].get("line_total", "0"))) == bedrag:
            return idx
    for idx in ruimte:
        if int(lines[idx].get("quantity", 0)) == stuks:
            return idx
    if ruimte:
        return ruimte[0]
    return kandidaten[0] if kandidaten else None


def _validate_cumulative_lines(original: Invoice, corrections: list[dict[str, int]]) -> None:
    """Per factuurregel nooit meer stuks crediteren dan er op de factuur stonden.

    Elke correctie gaat uit van de originele aantallen. Zonder deze check kon
    dezelfde correctie twee keer worden ingediend (binnen het factuurtotaal) en
    stortte Mollie het bedrag twee keer terug. Oudere creditregels zonder
    ``credit_line_index`` tellen bij één regel (zie ``_oude_regel_index``).
    """
    for corr in corrections:
        idx = corr["line_index"]
        line = original.line_items[idx]
        credited = credited_quantity(original, idx)
        delta = int(line.get("quantity", 0)) - corr["new_quantity"]
        if credited + delta > int(line.get("quantity", 0)):
            raise InvoiceValidationError(
                f"Van {line.get('product_name', 'deze regel')} is al {credited} gecrediteerd; "
                f"er kan nog {int(line.get('quantity', 0)) - credited} bij.",
                invoice_number=original.invoice_number,
            )


def _validate_corrections(
    corrections: list[dict[str, int]],
    line_items: list[dict[str, Any]],
) -> None:
    """Valideer correcties tegen de originele line_items."""
    if not corrections:
        raise InvoiceValidationError("Geen correcties opgegeven")

    seen_indices: set[int] = set()
    has_change = False

    for corr in corrections:
        idx = corr.get("line_index")
        new_qty = corr.get("new_quantity")

        if idx is None or new_qty is None:
            raise InvoiceValidationError(
                "Correctie mist 'line_index' of 'new_quantity'",
            )

        if idx < 0 or idx >= len(line_items):
            raise InvoiceValidationError(
                f"line_index {idx} bestaat niet (factuur heeft {len(line_items)} regels)",
            )

        if idx in seen_indices:
            raise InvoiceValidationError(
                f"Dubbele line_index {idx} in correcties",
            )
        seen_indices.add(idx)

        if new_qty < 0:
            raise InvoiceValidationError(
                f"new_quantity moet >= 0 zijn, got {new_qty} voor regel {idx}",
            )

        original_qty = line_items[idx].get("quantity", 0)
        if new_qty >= original_qty:
            raise InvoiceValidationError(
                f"new_quantity ({new_qty}) moet lager zijn dan origineel "
                f"({original_qty}) voor regel {idx}",
            )

        if new_qty != original_qty:
            has_change = True

    if not has_change:
        raise InvoiceValidationError("Minstens 1 regel moet afwijken van origineel")


# ============================================================
# Snapshot builders
# ============================================================

_ZERO = Decimal("0.00")


def _build_credit_line_items(
    original_items: list[dict[str, Any]],
    corrections: list[dict[str, int]],
    earlier: dict[int, tuple[int, Decimal, Decimal]] | None = None,
) -> list[dict[str, Any]]:
    """Bouw negatieve line_items voor de gecorrigeerde regels.

    ``earlier`` (uit ``_earlier_credits``) laat het laatste deel van een regel het
    exacte restbedrag crediteren, zodat delen samen nooit boven de regel uitkomen.
    """
    credit_items: list[dict[str, Any]] = []

    for corr in corrections:
        idx = corr["line_index"]
        new_qty = corr["new_quantity"]
        item = original_items[idx]

        try:
            parsed = _parse_credit_line(item, new_qty, (earlier or {}).get(idx, _NIETS))
        except (ValueError, KeyError, TypeError, ArithmeticError):
            logger.exception(
                "credit_line_parse_failed",
                line_index=idx,
            )
            continue

        if parsed is not None:
            parsed["credit_line_index"] = idx
            credit_items.append(parsed)

    return credit_items


def _parse_credit_line(
    item: dict[str, Any],
    new_qty: int,
    al: tuple[int, Decimal, Decimal] = _NIETS,
) -> dict[str, Any] | None:
    """Parse een originele line_item en bouw de negatieve credit-regel.

    ``al`` is wat eerdere creditfacturen van deze regel al crediteerden (stuks, bedrag,
    btw). Maakt deze credit de regel compleet na eerdere delen, dan krijgt hij het
    restbedrag in plaats van een eigen afronding: twee keer 1 van 2 stuks a 4,585
    werd anders 4,59 + 4,59 = 9,18 op een regel van 9,17. Returns None als delta 0 is.
    """
    original_qty = item.get("quantity", 0)
    delta = original_qty - new_qty

    if delta <= 0:
        return None

    unit_price = _safe_decimal(item.get("unit_price"), "unit_price")
    tax_rate = _safe_decimal(item.get("tax_rate"), "tax_rate")
    line_total = _safe_decimal(item.get("line_total"), "line_total")
    line_tax = _safe_decimal(item.get("line_tax"), "line_tax")

    # Crediteer de oorspronkelijke factuur-grondslag (line_total) + btw, niet een
    # herberekening uit de display-stuksprijs. Volledige regel = exact de
    # originele bedragen (geen herafronding); deel-credit naar rato van de stuks.
    al_stuks, al_bedrag, al_btw = al
    if 0 < al_stuks and al_stuks + delta == original_qty:
        credit_total = line_total - al_bedrag
        credit_tax = line_tax - al_btw
    elif 0 < delta < original_qty:
        frac = Decimal(delta) / Decimal(original_qty)
        credit_total = (line_total * frac).quantize(CENTS, rounding=ROUND_HALF_UP)
        credit_tax = (line_tax * frac).quantize(CENTS, rounding=ROUND_HALF_UP)
    else:
        credit_total = line_total
        credit_tax = line_tax

    credit_line: dict[str, Any] = {
        "product_name": item.get("product_name", "Onbekend product"),
        "quantity": -delta,
        "unit_price": str(unit_price),
        "tax_rate": str(tax_rate),
        "line_total": str(-credit_total),
        "line_tax": str(-credit_tax),
        "is_shipping": item.get("is_shipping", False),
    }
    # Kortingsnotitie zoals op de factuur: alleen weergave, het bedrag is al gekort.
    from promotions.services.readside import credit_promo_fields

    credit_line.update(credit_promo_fields(item, delta, original_qty, al_stuks))
    # Grootboekcode van de originele regel mee; oude snapshots zonder de sleutel
    # vallen pas bij de push terug op 0000.
    if "ledger_category" in item:
        credit_line["ledger_category"] = item["ledger_category"]
    # Herkomst en taal van de regeltekst zoals op de factuur (COMMIT_63/64); oude
    # factuurregels zonder deze sleutels blijven zonder.
    for sleutel in ("text_language", "text_status"):
        if sleutel in item:
            credit_line[sleutel] = item[sleutel]
    return credit_line


def _safe_decimal(value: Any, field_name: str) -> Decimal:
    """Veilig parsen naar Decimal met fallback naar 0."""
    if value is None:
        logger.warning("credit_note_missing_field", field=field_name)
        return _ZERO
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        logger.warning(
            "credit_note_invalid_decimal",
            field=field_name,
            value=value,
        )
        return _ZERO


def _generate_and_store_pdf(credit_note: Invoice) -> None:
    """Genereer PDF voor creditfactuur en sla op in pdf_file veld."""
    from django.core.files.base import ContentFile

    from orders.services.invoice_pdf_naming import make_pdf_filename
    from orders.services.invoice_pdf_render import render_invoice_pdf

    try:
        # Documenttaal van de creditfactuur zelf, gelijk aan de originele factuur (COMMIT_64/65).
        pdf_bytes = render_invoice_pdf(credit_note)
        filename = make_pdf_filename(credit_note.invoice_number, prefix="creditfactuur")
        credit_note.pdf_file.save(filename, ContentFile(pdf_bytes), save=True)
        logger.info(
            "credit_note_pdf_generated",
            credit_note_number=credit_note.invoice_number,
            credit_note_id=credit_note.id,
        )
    except Exception:
        logger.error(
            "credit_note_pdf_generation_failed",
            credit_note_number=credit_note.invoice_number,
            credit_note_id=credit_note.id,
            exc_info=True,
        )
