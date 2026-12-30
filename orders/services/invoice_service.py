"""
Invoice service for creating invoices with frozen snapshots.

Public API:
- create_invoice_for_order(): wrapper around create_invoice_for_orders (single order)
- create_invoice_for_orders(): atomic snapshots + Invoice creation (1 or more orders)
- generate_invoice_number(): race-safe counter with retry
- regenerate_invoice_pdf(): stub (PDF renderer is step 5c)
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db import IntegrityError, transaction
from django.utils import timezone

from core.exceptions import (
    InvoiceNumberError,
    InvoicePDFError,
    InvoiceValidationError,
)
from core.logging import get_logger, log_exception
from orders.services.accounting_lines import ledger_category_for_line
from orders.services.invoice_line_text import invoice_line_text
from orders.services.vat_mode import order_prices_include_vat
from pricing.utils import CENTS, quantize_for_display
from pricing.vat import compute_totals, compute_vat_breakdown
from products.services.verzendproduct import TOESLAG_SOORT
from promotions.services.readside import invoice_promo_fields, promo_discount_summary

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import Invoice, Order, OrderLine

# Status richting pakket van een kopiebon: hoort er niet in (niet "out_of_scope": dat zet een
# vroegere startdatum terug op pending).
VIA_DAGOMZET = "via_dagomzet"

logger = get_logger(__name__)

# --- Verplichte keys per snapshot type ---

_LINE_ITEM_REQUIRED_KEYS = frozenset(
    {"product_name", "quantity", "unit_price", "tax_rate", "line_total", "line_tax", "is_shipping"}
)
_VAT_BREAKDOWN_REQUIRED_KEYS = frozenset({"rate", "rate_display", "base", "amount"})
_RECIPIENT_REQUIRED_KEYS = frozenset(
    {"company", "person", "email", "phone", "address_lines", "vat_id", "kvk_number"}
)


# ============================================================
# Public API
# ============================================================


def create_invoice_for_order(order: Order, tenant: Tenant, *, actor: Any = None) -> Invoice:
    """
    Maak een factuur aan voor een enkele order.

    Wrapper rond create_invoice_for_orders voor backwards compatibility.

    Raises:
        InvoiceValidationError: precondities niet voldaan
        InvoiceNumberError: counter race condition na max retries
    """
    invoice = create_invoice_for_orders([order], tenant)
    if order.needs_no_payment and invoice.total_incl_vat <= 0:
        # EUR 0 zonder betaalwijze (cadeauorder): voldaan zonder Payment, zodat er
        # nooit een betaallink, herinnering of aanmaning volgt (spec 37).
        invoice.is_paid = True
        invoice.paid_at = timezone.now()
        invoice.save(update_fields=["is_paid", "paid_at"])

    from core.services.activity_log import log_activity

    log_activity(
        tenant=tenant,
        actor=actor,
        action="invoice_created",
        target_type="invoice",
        target_id=invoice.pk,
        target_label=invoice.invoice_number,
    )

    return invoice


def _sluit_open_orderlinks(orders: list[Order]) -> None:
    """Trek open order-betaallinks in; lukt dat niet, dan geen factuur.

    Na het factureren betaalt de klant via de factuurlink, niet langs twee wegen
    (Hertest 2, 11 dec 2026). ``LinkNietDicht`` wordt een ``InvoiceValidationError``,
    zodat de transactie van de aanroeper terugrolt.
    """
    from orders.services.order_payment_link_opnieuw import (
        LinkNietDicht,
        sluit_open_link_voor_factuur,
    )

    for o in orders:
        try:
            sluit_open_link_voor_factuur(o)
        except LinkNietDicht as exc:
            raise InvoiceValidationError(
                f"Bestelling {o.order_number} heeft een openstaand betaalverzoek dat niet bij "
                "Mollie kon worden ingetrokken. Er is geen factuur gemaakt; probeer het later "
                "opnieuw.",
                order_id=o.id,
            ) from exc


def _reject_split_orders(orders: list[Order]) -> None:
    """Weiger bestellingen die door een splitsing geen eigen factuur mogen krijgen.

    - De moeder van een splitsing: factureer de deelbestellingen.
    - Een deelbestelling die via de moeder is betaald: de moeder draagt de omzet al
      (dagomzet) en de deelbestelling heeft geen eigen betaling. Een factuur zou
      open blijven staan en de omzet dubbel tellen. De kassa weigert dit ook
      (``kassa/services/factuur.py``). Zie docs/reference/ORDER_SPLIT_INVARIANTS.md.
    """
    split_parents = [o for o in orders if o.is_split_parent]
    if split_parents:
        ids = ", ".join(str(o.id) for o in split_parents)
        raise InvoiceValidationError(
            f"Kan geen factuur maken voor gesplitste bestelling(en): {ids}. "
            f"Factureer de individuele deelbestellingen."
        )
    paid_children = [o for o in orders if o.paid_via_split_parent]
    if paid_children:
        nummers = ", ".join(o.order_number or str(o.id) for o in paid_children)
        raise InvoiceValidationError(
            f"Kan geen factuur maken voor {nummers}: deze deelbestelling is al betaald "
            f"via de hoofdbestelling en de omzet is daar geboekt."
        )


def create_invoice_for_orders(orders: list[Order], tenant: Tenant) -> Invoice:
    """
    Maak een (verzamel)factuur aan voor een of meerdere orders.

    Bij meerdere orders: order_header entries in line_items, per-order afronding.
    Bij 1 order: backwards compatible format (geen order_header).

    Raises:
        InvoiceValidationError: precondities niet voldaan
        InvoiceNumberError: counter race condition na max retries
    """
    from branding.models import BrandKit
    from orders.models import Invoice
    from orders.models import Order as OrderModel

    logger.info(
        "invoice_create_orders_started",
        order_count=len(orders),
        order_ids=[o.id for o in orders],
    )

    try:
        # --- Validatie buiten transactie ---
        if not orders:
            raise InvoiceValidationError("Geen orders opgegeven")

        _reject_split_orders(orders)

        customer_ids = {o.customer_id for o in orders}
        if len(customer_ids) > 1:
            raise InvoiceValidationError(
                "Alle orders moeten van dezelfde klant zijn",
                order_ids=[o.id for o in orders],
            )

        tenant_ids = {o.tenant_id for o in orders}
        if len(tenant_ids) > 1:
            raise InvoiceValidationError(
                "Alle orders moeten van dezelfde tenant zijn",
                order_ids=[o.id for o in orders],
            )

        missing: list[str] = []
        if not (tenant.kvk_number or "").strip():
            missing.append("kvk_number")
        if not (tenant.btw_number or "").strip():
            missing.append("btw_number")
        if not (tenant.iban or "").strip():
            missing.append("iban")
        if missing:
            raise InvoiceValidationError(
                f"Tenant mist verplichte velden: {', '.join(missing)}",
            )

        # --- Atomic: lock, validate, build, create ---
        with transaction.atomic():
            # Lock orders to prevent double-invoicing
            locked_orders = list(
                OrderModel.objects.select_for_update()
                .filter(pk__in=[o.pk for o in orders])
                .select_related("customer")
            )

            # Validate with lock: no existing invoice, has lines
            for o in locked_orders:
                if o.invoice_id is not None:
                    raise InvoiceValidationError(
                        f"Order {o.order_number} heeft al een factuur",
                        order_id=o.id,
                    )
                if not o.lines.exists():
                    raise InvoiceValidationError(
                        "Order heeft geen orderlines",
                        order_id=o.id,
                    )

            # Open order-betaallink dicht vóór de factuur ontstaat (Hertest 2).
            _sluit_open_orderlinks(locked_orders)

            brandkit = BrandKit.load(tenant)

            # Snapshots bouwen. De btw-stand (incl/B2C vs excl/B2B) wordt 1x
            # bepaald via de gedeelde mode-helper; 1 factuur = 1 klant = 1 stand.
            prices_include_vat = order_prices_include_vat(locked_orders[0])
            line_items = _build_line_items_snapshot(locked_orders)
            vat_breakdown = _build_vat_breakdown(line_items, prices_include_vat=prices_include_vat)
            total_excl_vat, total_vat, total_incl_vat = _calculate_totals(
                line_items, prices_include_vat=prices_include_vat
            )
            recipient = _build_recipient_snapshot(locked_orders[0])
            from orders.services.invoice_language import factuurtaal

            # Documenttaal bevriezen bij aanmaken (COMMIT_62); totalen hangen er niet van af.
            document_language = factuurtaal(locked_orders, tenant)

            # Schema validatie (safety check)
            _validate_snapshot_schema(line_items, vat_breakdown, recipient)

            # Due date: order.payment_term_days -> fallback BrandKit
            invoice_date_val = date.today()
            payment_term_days = locked_orders[0].payment_term_days
            if payment_term_days is None:
                payment_term_days = brandkit.invoice_payment_terms_days
            due_date_val = invoice_date_val + timedelta(days=payment_term_days)

            # Factuurnummer genereren + Invoice aanmaken.
            # Retry als het nummer al bezet is (counter out-of-sync).
            max_create_retries = 10
            for create_attempt in range(max_create_retries):
                invoice_number = generate_invoice_number(tenant)
                try:
                    with transaction.atomic():
                        invoice = Invoice.objects.create(
                            invoice_number=invoice_number,
                            tenant=tenant,
                            invoice_date=invoice_date_val,
                            due_date=due_date_val,
                            total_excl_vat=total_excl_vat,
                            total_vat=total_vat,
                            total_incl_vat=total_incl_vat,
                            line_items=line_items,
                            vat_breakdown=vat_breakdown,
                            recipient_snapshot=recipient,
                            language=document_language,
                        )
                    break
                except IntegrityError as exc:
                    if create_attempt == max_create_retries - 1:
                        raise InvoiceNumberError(
                            f"Factuurnummer bezet na {max_create_retries} pogingen",
                            details={"tenant_id": tenant.id, "last_tried": invoice_number},
                        ) from exc
                    logger.warning(
                        "invoice_number_collision_retry",
                        invoice_number=invoice_number,
                        attempt=create_attempt + 1,
                    )
                    continue

            # Orders koppelen
            from orders.services.accounting_entries import lock_daily_revenues
            from orders.services.daily_revenue_correction import (
                handle_order_cancellation_for_daily_revenue,
            )

            # Eén factuur kan bestellingen uit meer dagen raken: alle dagomzet-rijen eerst op
            # slot in oplopende volgorde, zodat twee facturen elkaar niet kruislings blokkeren.
            lock_daily_revenues(o.daily_revenue_id for o in locked_orders)
            if _al_betaald(locked_orders, invoice):
                # Omzet één keer: de verkoop is betaald en staat in de dagomzet; deze
                # factuur is de kopiebon op naam en verhuist niets.
                _maak_kopiebon(invoice, locked_orders)
            for o in locked_orders:
                o.invoice = invoice
                o.save(update_fields=["invoice", "updated_at"])
                if invoice.via_dagomzet:
                    continue
                # Fix 2: zat de order al in een (mogelijk gesyncte) dagomzet, dan die
                # boeking corrigeren/herberekenen zodat de order niet dubbel telt
                # (dagomzet + factuur). NA o.save zodat de invoice-FK gepersisteerd is
                # voordat de hook-save (die alleen daily_revenue whitelistt) draait.
                # Binnen de buitenste atomic, dus factuur + correctie committen samen.
                if o.daily_revenue_id is not None:
                    handle_order_cancellation_for_daily_revenue(o)

            # Binnen de atomic en vóór _plan_betaallink: een factuur voor orders die
            # al volledig betaald zijn krijgt zo nooit een betaallink of herinnering.
            markeer_voldaan_door_betalingen(invoice, locked_orders)

    except InvoiceValidationError:
        logger.warning(
            "invoice_create_validation_failed",
            order_ids=[o.id for o in orders],
            exc_info=True,
        )
        raise
    except InvoiceNumberError:
        raise
    except Exception as e:
        log_exception(
            logger,
            "invoice_create_orders_atomic_failed",
            e,
            order_ids=[o.id for o in orders],
        )
        raise

    logger.info(
        "invoice_created",
        invoice_number=invoice.invoice_number,
        invoice_id=invoice.id,
        order_count=len(locked_orders),
        total_incl_vat=str(invoice.total_incl_vat),
    )

    _plan_betaallink(invoice)
    return invoice


def _plan_betaallink(invoice: Invoice) -> None:
    """Maak na de commit de Mollie-betaallink, zodat de PDF altijd een iDEAL-kaart heeft.

    Voorheen ontstond de link pas bij het mailen; een factuur die de bakker zelf
    doorstuurt (klant zonder e-mail) had dan geen iDEAL-route. Na de commit,
    omdat het een externe call is die nooit een factuur-transactie mag
    ophouden of terugdraaien. Een factuur die intussen al betaald is (webshop
    via Mollie, cadeau) krijgt geen link. ``create_invoice_payment_link`` faalt
    zacht en is idempotent.
    """
    from orders.models import Invoice as InvoiceModel

    invoice_id = invoice.pk

    def _maak() -> None:
        from orders.services.invoice_email import create_invoice_payment_link

        verse = InvoiceModel.objects.filter(pk=invoice_id).select_related("tenant").first()
        if verse is None or verse.is_paid or verse.is_credit_note or verse.total_incl_vat <= 0:
            return
        create_invoice_payment_link(verse)

    transaction.on_commit(_maak)


def _al_betaald(orders: list[Order], invoice: Invoice) -> bool:
    """Betaald bij of vóór de levering: niet op rekening, en de betalingen dekken het totaal."""
    from orders.services.boekketen_rem import factuurroute_aan

    if not factuurroute_aan(invoice.tenant):
        return False
    if any((o.payment_method or "") == "on_account" for o in orders):
        return False
    return betalingen_dekken(orders, invoice.total_incl_vat)


def _maak_kopiebon(invoice: Invoice, orders: list[Order]) -> None:
    """Zet de factuur als kopiebon: betaald, via de dagomzet, nooit naar het pakket."""
    # audit: geen gebruikersactie - stap van de factuur-engine; de aanroeper logt de factuur
    invoice.via_dagomzet = True
    invoice.is_paid = True
    invoice.paid_at = timezone.now()
    invoice.accounting_sync_status = VIA_DAGOMZET
    invoice.save(update_fields=["via_dagomzet", "is_paid", "paid_at", "accounting_sync_status"])


def betalingen_dekken(orders: list[Order], bedrag: Decimal) -> bool:
    """Dekken de betaalde Payments van deze orders samen ``bedrag``?

    Waarheids-contract: geld tellen op de betaalde Payment, nooit op
    ``order.payment_method`` of ``outstanding_balance``. Eén regel voor de
    factuur-engine en voor wat de kassa als "al betaald" toont. Een split-kind
    zonder eigen Payment (voldaan via de moeder) telt hier dus NIET als gedekt.
    """
    from django.db.models import Sum

    from payments.models import Payment

    if bedrag <= 0:
        return False
    # tenant-unscoped: gescoopt via de tenant-gebonden orders van de caller
    betaald = Payment.objects.filter(order_id__in=[o.pk for o in orders], status="paid").aggregate(
        som=Sum("amount")
    )["som"] or Decimal("0")
    return bool(betaald >= bedrag)


def markeer_voldaan_door_betalingen(invoice: Invoice, orders: list[Order]) -> bool:
    """Zet de factuur op betaald als de betaalde Payments van de orders het totaal dekken.

    Een factuur die achteraf wordt gemaakt voor een order die al online en aan de
    balie is afgerekend (webshop + bijbetaling bij afhalen) was anders open: met
    betaallink, herinneringen en aanmaning terwijl het geld al binnen is.
    Gedeeltelijk betaald blijft open. Returnt of de factuur nu betaald is gezet.

    De Moneybird-betaalboeking wordt alleen gevlagd als de sync elke betaling kan
    boeken (Mollie- of bitcoinkenmerk). Contant of een pin zonder kenmerk bleef
    anders eeuwig "in wachtrij" staan.
    """
    # audit: geen gebruikersactie - stap van de factuur-engine of kassa-factuur (loggen zelf)
    from django.db.models import Q

    from orders.services.accounting_payment_sync import flag_payment_pending
    from payments.models import Payment

    if invoice.is_paid or invoice.is_credit_note or invoice.via_dagomzet:
        return False
    if not betalingen_dekken(orders, invoice.total_incl_vat):
        return False
    invoice.is_paid = True
    invoice.paid_at = timezone.now()
    invoice.save(update_fields=["is_paid", "paid_at"])
    zonder_mollie = Q(mollie_payment_id__isnull=True) | Q(mollie_payment_id="")
    zonder_btc = Q(btcpay_invoice_id__isnull=True) | Q(btcpay_invoice_id="")
    # tenant-unscoped: gescoopt via de tenant-gebonden orders van deze factuur
    onboekbaar = Payment.objects.filter(
        zonder_mollie & zonder_btc, order_id__in=[o.pk for o in orders], status="paid"
    ).exists()
    if not onboekbaar:
        flag_payment_pending(invoice)
    return True


def create_collected_invoice(orders: list[Order], tenant: Tenant) -> Invoice:
    """Maak een verzamelfactuur voor on-rekening orders (cron + 'Genereer facturen'-knop).

    Use-case-laag boven de engine ``create_invoice_for_orders``: dit is het fail-closed
    vangnet (ADR-0002 regel 2) voor het verzamelfactuur-pad. Elke order MOET in
    ``Order.objects.billable(tenant)`` zitten - dezelfde single source die de selectie
    (cron/paneel/knop) voedt, hier HERGEBRUIKT i.p.v. nageschreven, zodat buitendeur en
    vangnet niet kunnen driften. Een caller die de billable-selectie overslaat (bv. een
    pending of niet-on_account order, of een order van een andere tenant) krijgt een
    ``InvoiceValidationError``, niet stil een ongeldige verzamelfactuur.

    De losse-order-flows (factuur op verzoek, handmatig, download) gaan bewust NIET via
    deze functie: die factureren legitiem niet-completed / niet-on_account orders en
    roepen de engine direct aan.

    Raises:
        InvoiceValidationError: een order valt buiten ``billable(tenant)``.
        InvoiceNumberError: counter race condition na max retries (uit de engine).
    """
    from orders.models import Order as OrderModel

    if not orders:
        raise InvoiceValidationError("Geen orders opgegeven")

    billable_ids = set(OrderModel.objects.billable(tenant).values_list("id", flat=True))
    not_billable = [o for o in orders if o.id not in billable_ids]
    if not_billable:
        ids = ", ".join(str(o.id) for o in not_billable)
        raise InvoiceValidationError(
            f"Order(s) niet factureerbaar voor een verzamelfactuur: {ids}. "
            f"Alleen voltooide op-rekening-orders zonder factuur komen in aanmerking.",
            order_ids=[o.id for o in not_billable],
        )

    return create_invoice_for_orders(orders, tenant)


def generate_invoice_number(tenant: Tenant) -> str:
    """
    Genereer volgend factuurnummer.

    Format: {prefix}-{jaar}-{volgnummer:04d}
    Bijv: MF-2026-0001

    MOET binnen transaction.atomic() aangeroepen worden (of maakt eigen savepoint).
    Max 3 retries bij IntegrityError op counter create-path.

    Raises:
        InvoiceNumberError: na 3 gefaalde retries
    """
    from orders.models import InvoiceCounter

    year = date.today().year
    prefix = tenant.invoice_prefix or "MF"

    max_retries = 3
    for attempt in range(max_retries):
        try:
            with transaction.atomic():
                seq = InvoiceCounter.next_number(tenant, year)
            return f"{prefix}-{year}-{seq:04d}"
        except IntegrityError as exc:
            if attempt == max_retries - 1:
                raise InvoiceNumberError(
                    f"Factuurnummer generatie gefaald na {max_retries} retries",
                    details={"tenant_id": tenant.id, "year": year},
                ) from exc
            continue

    # Unreachable, but satisfies type checker
    raise InvoiceNumberError(  # pragma: no cover
        "Factuurnummer generatie gefaald",
        details={"tenant_id": tenant.id, "year": year},
    )


def generate_credit_note_number(tenant: Tenant) -> str:
    """
    Genereer volgend creditfactuurnummer.

    Format: {prefix}-{jaar}-{volgnummer:04d}
    Bijv: CN-2026-0001

    MOET binnen transaction.atomic() aangeroepen worden (of maakt eigen savepoint).
    Max 3 retries bij IntegrityError op counter create-path.

    Raises:
        InvoiceNumberError: na 3 gefaalde retries
    """
    from orders.models import InvoiceCreditCounter

    year = date.today().year
    prefix = tenant.credit_note_prefix or "CN"

    max_retries = 3
    for attempt in range(max_retries):
        try:
            with transaction.atomic():
                seq = InvoiceCreditCounter.next_number(tenant, year)
            return f"{prefix}-{year}-{seq:04d}"
        except IntegrityError as exc:
            if attempt == max_retries - 1:
                raise InvoiceNumberError(
                    f"Creditfactuurnummer generatie gefaald na {max_retries} retries",
                    details={"tenant_id": tenant.id, "year": year},
                ) from exc
            continue

    # Unreachable, but satisfies type checker
    raise InvoiceNumberError(  # pragma: no cover
        "Creditfactuurnummer generatie gefaald",
        details={"tenant_id": tenant.id, "year": year},
    )


def regenerate_invoice_pdf(invoice: Invoice) -> None:
    """
    Genereer PDF opnieuw voor bestaand Invoice (bijv. na eerdere fout).

    Alleen mogelijk als invoice.has_pdf is False.

    Raises:
        InvoicePDFError: als PDF al bestaat (juridisch document)
        NotImplementedError: altijd (PDF renderer is stap 5c)
    """
    if invoice.has_pdf:
        raise InvoicePDFError(
            "Factuur heeft al een PDF (juridisch document, niet overschrijven)",
            invoice_number=invoice.invoice_number,
        )
    # PDF generatie wordt geimplementeerd in stap 5c
    raise NotImplementedError("PDF generatie wordt geimplementeerd in stap 5c")


# ============================================================
# Interne helpers
# ============================================================


def _validate_preconditions(order: Order, tenant: Tenant) -> None:
    """
    Valideer precondities voor facturering.

    Raises:
        InvoiceValidationError: bij gefaalde validatie
    """
    # 1. Order heeft geen factuur
    if order.invoice_id is not None:
        raise InvoiceValidationError(
            "Order heeft al een factuur",
            order_id=order.id,
        )

    # 2. Order heeft orderlines
    if not order.lines.exists():
        raise InvoiceValidationError(
            "Order heeft geen orderlines",
            order_id=order.id,
        )

    # 3. Tenant heeft kvk, btw, iban
    missing: list[str] = []
    if not (tenant.kvk_number or "").strip():
        missing.append("kvk_number")
    if not (tenant.btw_number or "").strip():
        missing.append("btw_number")
    if not (tenant.iban or "").strip():
        missing.append("iban")
    if missing:
        raise InvoiceValidationError(
            f"Tenant mist verplichte velden: {', '.join(missing)}",
            order_id=order.id,
        )


def _build_line_items_snapshot(orders: list[Order]) -> list[dict[str, Any]]:
    """
    Bouw line_items snapshot uit OrderLines.

    Bedragen als string (Decimal-veilig). is_shipping markering.
    Bij meerdere orders: order_header entries per order + order_reference per item.
    Bij 1 order: geen order_header (backwards compatible).

    Raises:
        InvoiceValidationError: als tax_rate niet resolvable
    """
    line_items: list[dict[str, Any]] = []
    is_multi = len(orders) > 1

    for order in orders:
        orderlines = list(order.lines.select_related("product__vat_category").all())
        promo = promo_discount_summary(order)  # actiekorting: alleen weergave, al in de regels

        if is_multi:
            order_excl = sum((ol.total_price for ol in orderlines), Decimal("0.00"))
            order_tax = sum((ol.total_tax or Decimal("0.00") for ol in orderlines), Decimal("0.00"))
            order_total = (order_excl + order_tax).quantize(Decimal("0.01"))
            line_items.append(
                {
                    "type": "order_header",
                    "order_number": order.order_number or "",
                    "order_date": str(order.order_date.date()),
                    "order_total": str(order_total),
                }
            )

        for ol in orderlines:
            tax_rate = _resolve_tax_rate(ol)
            # Naam (met variant) uit het bewijs op de orderregel, niet uit het actuele
            # product (COMMIT_63); bestaande facturen blijven hun eigen snapshot.
            tekst = invoice_line_text(ol)
            item: dict[str, Any] = {
                "product_name": tekst.name,
                "text_language": tekst.language,
                "text_status": tekst.status,
                "product_id": ol.product_id,
                "quantity": ol.quantity,
                "unit_price": str(quantize_for_display(ol.unit_price)),
                "tax_rate": str(tax_rate),
                "line_total": str(ol.total_price),
                "line_tax": str(ol.total_tax or Decimal("0.00")),
                # De toeslag kleine bestelling krijgt een eigen regel met naam, niet
                # opgeteld in "Verzendkosten" (grootboek blijft verzendkosten).
                "is_shipping": bool(
                    ol.product
                    and ol.product.is_shipping_fee
                    and ol.product.shipping_kind != TOESLAG_SOORT
                ),
                "custom_text": ol.custom_text or "",
                "ledger_category": ledger_category_for_line(ol),
            }
            item.update(invoice_promo_fields(promo, ol))
            if is_multi:
                item["order_reference"] = order.order_number or ""
            line_items.append(item)

    return line_items


def _vat_lines_from_snapshot(
    line_items: list[dict[str, Any]],
    *,
    prices_include_vat: bool,
) -> list[tuple[Decimal, Decimal]]:
    """Grondslag-regels ``(bedrag, tarief)`` voor ``pricing.vat``.

    In de excl-stand (B2B) is het bedrag ``line_total`` (excl). In de
    incl-stand (B2C) is het bedrag ``line_total + line_tax`` (= incl, wat de
    klant betaalde), zodat ``pricing.vat`` de btw per tarief uit de incl haalt.
    ``order_header``-regels (geen ``tax_rate``) worden overgeslagen.
    Verzendkosten zijn gewone regels en tellen mee bij hun eigen tarief.
    Identieke input voor zowel breakdown als totalen, zodat
    ``sum(vat_breakdown.amount) == total_vat`` per constructie klopt.
    """
    lines: list[tuple[Decimal, Decimal]] = []
    for item in line_items:
        if item.get("type") == "order_header":
            continue
        amount = Decimal(item["line_total"])
        if prices_include_vat:
            amount += Decimal(item["line_tax"])
        lines.append((amount, Decimal(item["tax_rate"])))
    return lines


def _build_vat_breakdown(
    line_items: list[dict[str, Any]],
    *,
    prices_include_vat: bool,
) -> list[dict[str, Any]]:
    """Groepeer BTW per tarief via de centrale module (``pricing.vat``).

    Per tarief over de HELE factuur, eenmalig ROUND_HALF_UP - niet per
    regel of per order afgerond. De stand (incl/excl) komt van de gedeelde
    mode-helper. Vertaalt de Decimal-breakdown terug naar de bevroren
    snapshot-vorm (str-velden). Zie ``docs/features/btw-afronding.md``.
    """
    breakdown = compute_vat_breakdown(
        _vat_lines_from_snapshot(line_items, prices_include_vat=prices_include_vat),
        prices_include_vat=prices_include_vat,
    )
    return [
        {
            "rate": str(rate),
            "rate_display": f"{rate * 100:.0f}%",
            "base": str(bucket.base_excl),
            "amount": str(bucket.vat),
        }
        for rate, bucket in breakdown.items()
    ]


def _calculate_totals(
    line_items: list[dict[str, Any]],
    *,
    prices_include_vat: bool,
) -> tuple[Decimal, Decimal, Decimal]:
    """Bereken ``(total_excl_vat, total_vat, total_incl_vat)`` via ``pricing.vat``.

    ``total_vat`` komt uit dezelfde per-tarief-breakdown (geen tweede
    afrondingsplek). In de incl-stand is ``total_incl`` exact gelijk aan wat
    de klant betaalde, en is ``total_excl`` de daaruit afgeleide (autoritatieve)
    grondslag - niet per se de som van de display-regel-excls.
    """
    total_excl, total_vat, _ = compute_totals(
        _vat_lines_from_snapshot(line_items, prices_include_vat=prices_include_vat),
        prices_include_vat=prices_include_vat,
    )
    total_excl = total_excl.quantize(CENTS)
    return (total_excl, total_vat, (total_excl + total_vat).quantize(CENTS))


def _build_recipient_snapshot(order: Order) -> dict[str, Any]:
    """
    Bouw klantblok snapshot.

    Fallback-chain:
    1. order.billing_company -> company
    2. order.billing_name -> person, fallback: customer.name
    3. order.billing_email -> email
    4. order.billing_phone -> phone
    5. order.billing_address + postcode + city -> address_lines, fallback: customer address
    6. order.billing_vat_id -> vat_id
    7. order.billing_kvk_number -> kvk_number

    Raises:
        InvoiceValidationError: als person EN email beide leeg
    """
    company = (order.billing_company or "").strip()
    person = (order.billing_name or "").strip() or (order.customer.name if order.customer else "")
    # Dedup: bij zakelijke klant zonder aparte contactpersoon valt person terug op
    # customer.name, vaak gelijk aan billing_company. Voorkom dat beide velden
    # dezelfde waarde bevatten (Moneybird zou de bedrijfsnaam dan als firstname sturen).
    if company and person.strip().lower() == company.strip().lower():
        person = ""
    email = (order.billing_email or "").strip()
    phone = (order.billing_phone or "").strip()
    vat_id = (order.billing_vat_id or "").strip()
    kvk_number = (order.billing_kvk_number or "").strip()

    # Address lines: billing address met fallback naar customer
    address_lines = _build_address_lines(order)

    if not person and not email:
        raise InvoiceValidationError(
            "Factuur vereist minimaal een naam of e-mailadres",
            order_id=order.id,
        )

    return {
        "company": company,
        "person": person,
        "email": email,
        "phone": phone,
        "address_lines": address_lines,
        "vat_id": vat_id,
        "kvk_number": kvk_number,
    }


def _build_address_lines(order: Order) -> list[str]:
    """Bouw adresregels uit billing-velden met fallback naar customer address."""
    from customers.models import Address

    addr_1 = (order.billing_address_1 or "").strip()
    addr_2 = (order.billing_address_2 or "").strip()
    postcode = (order.billing_postcode or "").strip()
    city = (order.billing_city or "").strip()

    # Als er order billing address data is, gebruik die
    if addr_1 or postcode or city:
        lines = []
        if addr_1:
            lines.append(addr_1)
        if addr_2:
            lines.append(addr_2)
        postcode_city = f"{postcode} {city}".strip()
        if postcode_city:
            lines.append(postcode_city)
        return lines

    # Fallback naar customer billing address
    if order.customer_id:
        addr = (
            Address.objects.filter(
                customer_id=order.customer_id,
                kind=Address.KIND_BILLING,
            )
            .order_by("id")
            .first()
        )
        if addr:
            lines = []
            if (addr.address_1 or "").strip():
                lines.append(addr.address_1.strip())
            if (addr.address_2 or "").strip():
                lines.append(addr.address_2.strip())
            pc = (addr.postcode or "").strip()
            ct = (addr.city or "").strip()
            postcode_city = f"{pc} {ct}".strip()
            if postcode_city:
                lines.append(postcode_city)
            return lines

    return []


def _resolve_tax_rate(orderline: OrderLine) -> Decimal:
    """
    Bepaal BTW-tarief voor een orderline.

    Prioriteit:
    1. orderline.tax_rate (snapshot)
    2. orderline.product.vat_category.rate (fallback)
    3. InvoiceValidationError (GEEN stille fallback naar 0%)

    Raises:
        InvoiceValidationError: als tarief niet bepaalbaar
    """
    if orderline.tax_rate is not None:
        return orderline.tax_rate

    if orderline.product and orderline.product.vat_category:
        return orderline.product.vat_category.rate

    raise InvoiceValidationError(
        f"BTW-tarief niet bepaalbaar voor orderline {orderline.id} "
        f"(product: {orderline.product.name if orderline.product else 'vrij bedrag'})",
        order_id=orderline.order_id,
    )


def _validate_snapshot_schema(
    line_items: list[dict[str, Any]],
    vat_breakdown: list[dict[str, Any]],
    recipient: dict[str, Any],
) -> None:
    """
    Valideer JSON snapshot structuur voor opslaan.

    Safety check: als dit faalt is er een bug in de service code.

    Raises:
        InvoiceValidationError: bij ontbrekende keys (CRITICAL log)
    """
    # line_items (skip order_header entries)
    for i, item in enumerate(line_items):
        if item.get("type") == "order_header":
            continue
        missing = _LINE_ITEM_REQUIRED_KEYS - set(item.keys())
        if missing:
            logger.critical(
                "invoice_snapshot_validation_failed",
                snapshot_type="line_items",
                index=i,
                missing_keys=sorted(missing),
            )
            raise InvoiceValidationError(
                f"line_items[{i}] mist keys: {', '.join(sorted(missing))}",
            )

    # vat_breakdown
    for i, item in enumerate(vat_breakdown):
        missing = _VAT_BREAKDOWN_REQUIRED_KEYS - set(item.keys())
        if missing:
            logger.critical(
                "invoice_snapshot_validation_failed",
                snapshot_type="vat_breakdown",
                index=i,
                missing_keys=sorted(missing),
            )
            raise InvoiceValidationError(
                f"vat_breakdown[{i}] mist keys: {', '.join(sorted(missing))}",
            )

    # recipient
    missing = _RECIPIENT_REQUIRED_KEYS - set(recipient.keys())
    if missing:
        logger.critical(
            "invoice_snapshot_validation_failed",
            snapshot_type="recipient",
            missing_keys=sorted(missing),
        )
        raise InvoiceValidationError(
            f"recipient mist keys: {', '.join(sorted(missing))}",
        )
