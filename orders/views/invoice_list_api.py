"""Orders views — JSON API for the invoice list page."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import HttpRequest, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from accounts.models import CustomerAccount
from core.constants import INVOICE_STATUS_BADGE_CLASSES, INVOICE_STATUS_LABELS
from core.logging import get_logger
from core.mixins import role_required
from core.models import TenantStaff
from core.services.activity_log import log_activity
from orders.forms import InvoiceSyncStatusFilterForm, InvoiceTabForm
from orders.models import FAILED_SYNC_STATUSES, Invoice, Order

if TYPE_CHECKING:
    from core.models import Tenant

logger = get_logger(__name__)

# Sort key mapping: query param -> ORM field
_INVOICE_SORT_KEYS: dict[str, str] = {
    "invoice_date": "invoice_date",
    "due_date": "due_date",
    "total_incl_vat": "total_incl_vat",
    "invoice_number": "invoice_number",
}


def _get_customer_name(snapshot: dict[str, str]) -> str:
    """Extract display name from recipient_snapshot (company > person)."""
    company = snapshot.get("company", "")
    person = snapshot.get("person", "")
    if company:
        return company
    return person


def _direct_debit_pending_ids(invoices: Any) -> set[int]:
    """Factuur-ids met een lopende automatische afschrijving.

    Eén query voor de hele pagina in plaats van per rij; de lijst laadt vaak en
    per rij zou dit een N+1 zijn.
    """
    from payments.services_direct_debit import pending_direct_debit_qs

    ids = [invoice.pk for invoice in invoices]
    return set(pending_direct_debit_qs(ids).values_list("invoice_id", flat=True))


def _invoice_status_fields(invoice: Invoice) -> dict[str, str]:
    """Statuscode plus het label en de badge-class uit de centrale mapping.

    De API gaf hier een eigen driewaardig vocabulaire terug (open/verlopen/
    betaald) dat de frontend nog eens naar labels mapte; daardoor heette dezelfde
    factuur op de lijst anders dan op het detail en op het klantprofiel. Nu komt
    de code uit ``Invoice.status`` en komen label en badge mee uit
    ``core/constants.py``, zodat de frontend niets meer hoeft te weten.
    """
    status = invoice.status
    return {
        "status": status,
        "status_label": str(INVOICE_STATUS_LABELS.get(status, status)),
        "status_badge_class": INVOICE_STATUS_BADGE_CLASSES.get(status, "badge--neutral"),
    }


def _reminder_fields(invoice: Invoice, tenant: Tenant, today: date) -> dict[str, Any]:
    """Herinnering-velden voor één factuurrij.

    ``next_action`` komt uit de beslislaag, niet uit een eigen berekening: de
    klok-chip in de lijst mag nooit iets anders beloven dan de cron van morgen
    daadwerkelijk doet. Bij een betaalde of afgeronde factuur is er geen volgende
    stap en blijft het veld leeg.
    """
    from orders.services.invoice_reminders import accounting_wait_days, next_step

    days_overdue = (today - invoice.due_date).days
    if invoice.is_paid or invoice.is_credit_note:
        # Een creditfactuur is geld naar de klant: nooit "te laat".
        days_overdue = 0
    step = next_step(invoice, tenant, today, wait_days=accounting_wait_days(tenant))
    return {
        "days_overdue": max(days_overdue, 0),
        "reminder_stage": invoice.reminder_stage,
        "dunning_ready": invoice.is_dunning_ready,
        "dunning_sent_at": (
            invoice.dunning_sent_at.isoformat() if invoice.dunning_sent_at else None
        ),
        "next_action": (
            {"label": str(step.label), "on": step.on.isoformat() if step.on else None}
            if step is not None
            else None
        ),
    }


def _not_sent_reason(invoice: Invoice) -> str:
    """Reden waarom een factuur nog niet verstuurd is (voor de Niet-verstuurd-tab).

    Afgeleid uit de factuurstaat: een al verstuurde factuur heeft geen reden;
    zonder e-mailadres in de snapshot kan 'ie niet automatisch verstuurd worden.
    """
    if invoice.sent_at:
        return ""
    snapshot = invoice.recipient_snapshot or {}
    if not snapshot.get("email", ""):
        return "geen e-mailadres"
    return "nog niet verstuurd"


@require_GET
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def invoice_list_api(request: HttpRequest) -> JsonResponse:
    """
    JSON API for the invoice list page.

    Query params: tab, search, sort, order, limit, offset.
    Response: { items: [...], counts: {...}, total: N }
    """
    today = date.today()
    tenant = request.tenant  # type: ignore[attr-defined]
    qs = Invoice.objects.filter(tenant=tenant)

    # --- Counts (before tab/search filtering) ---
    # Open en Te laat eisen een verzenddatum: zonder die eis telde "Open" ook
    # concepten mee die de klant nooit gekregen heeft, en stonden dezelfde
    # facturen dubbel in Open en Niet verstuurd. Zo sluit de indeling: elke
    # onbetaalde factuur zit in precies een van Open / Te laat / Niet verstuurd.
    # Een creditfactuur is geld naar de klant: nooit Open of Te laat; terugbetaald
    # telt bij Betaald (docs/features/creditfactuur-terugstorten.md).
    sent = Q(sent_at__isnull=False, is_credit_note=False)
    settled = Q(is_paid=True, is_credit_note=False) | Q(
        is_credit_note=True, refunded_at__isnull=False
    )
    counts = {
        "alle": qs.count(),
        "open": qs.filter(sent, is_paid=False, due_date__gte=today).count(),
        "verlopen": qs.filter(sent, is_paid=False, due_date__lt=today).count(),
        "betaald": qs.filter(settled).count(),
        "niet_verstuurd": qs.filter(sent_at__isnull=True, is_credit_note=False).count(),
    }

    # --- Tab filter (via Form; leeg/ongeldig = "alle", ADR-0002) ---
    tab_form = InvoiceTabForm(request.GET)
    tab = "alle"
    if tab_form.is_valid():
        tab = tab_form.cleaned_data["tab"] or "alle"
    if tab == "open":
        qs = qs.filter(sent, is_paid=False, due_date__gte=today)
    elif tab == "verlopen":
        qs = qs.filter(sent, is_paid=False, due_date__lt=today)
    elif tab == "betaald":
        qs = qs.filter(settled)
    elif tab == "niet_verstuurd":
        qs = qs.filter(sent_at__isnull=True, is_credit_note=False)

    # --- Search ---
    search = request.GET.get("search", "").strip()
    if search:
        qs = qs.filter(
            Q(invoice_number__icontains=search)
            | Q(recipient_snapshot__person__icontains=search)
            | Q(recipient_snapshot__company__icontains=search)
        )

    # --- Accounting sync-status filter (doorklik vanuit instellingen) ---
    sync_filter_form = InvoiceSyncStatusFilterForm(request.GET)
    if sync_filter_form.is_valid():
        sync_status = sync_filter_form.cleaned_data["accounting_sync_status"]
        if sync_status == "failed":
            # "failed" = alle gefaalde facturen (incl. failed_permanent), zodat de
            # doorklik-lijst hetzelfde toont als het belletje en de instellingen-teller.
            qs = qs.filter(accounting_sync_status__in=FAILED_SYNC_STATUSES)
        elif sync_status:
            qs = qs.filter(accounting_sync_status=sync_status)

    total = qs.count()

    # --- Sorting ---
    sort_field = _INVOICE_SORT_KEYS.get(request.GET.get("sort", ""), "invoice_date")
    sort_order = request.GET.get("order", "desc")
    if sort_order == "asc":
        ordering = sort_field
    else:
        ordering = f"-{sort_field}"
    qs = qs.order_by(ordering, "id")

    # --- Pagination ---
    try:
        limit = min(int(request.GET.get("limit", 50)), 200)
    except (ValueError, TypeError):
        limit = 50
    try:
        offset = max(int(request.GET.get("offset", 0)), 0)
    except (ValueError, TypeError):
        offset = 0

    page = qs.prefetch_related("orders", "credit_refunds")[offset : offset + limit]

    incasso_onderweg = _direct_debit_pending_ids(page)

    # --- Serialize ---
    items = []
    for inv in page:
        snapshot = inv.recipient_snapshot or {}
        related_orders = list(inv.orders.all())
        first_order_id = related_orders[0].pk if related_orders else None
        items.append(
            _reminder_fields(inv, tenant, today)
            | _invoice_status_fields(inv)
            | {
                "id": inv.pk,
                "invoice_number": inv.invoice_number,
                "customer_name": _get_customer_name(snapshot),
                "invoice_date": inv.invoice_date.isoformat(),
                "due_date": inv.due_date.isoformat(),
                "total_incl_vat": str(inv.total_incl_vat),
                "is_paid": inv.is_paid,
                "is_credit_note": inv.is_credit_note,
                "has_pdf": inv.has_pdf,
                "first_order_id": first_order_id,
                "sent_at": inv.sent_at.isoformat() if inv.sent_at else None,
                # Chip in de lijst: het geld is onderweg, dus de bakker hoeft
                # niet te bellen en de herinneringsladder zwijgt.
                "direct_debit_pending": inv.pk in incasso_onderweg,
                "not_sent_reason": _not_sent_reason(inv),
                "reminder_count": inv.reminder_count,
                "last_reminder_sent_at": (
                    inv.last_reminder_sent_at.isoformat() if inv.last_reminder_sent_at else None
                ),
                "accounting_sync_status": inv.accounting_sync_status,
                "accounting_synced_at": (
                    inv.accounting_synced_at.isoformat() if inv.accounting_synced_at else None
                ),
            }
        )

    return JsonResponse({"items": items, "counts": counts, "total": total})


@require_GET
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def invoice_detail_api(request: HttpRequest, invoice_id: int) -> JsonResponse:
    """
    JSON API for invoice detail / QuickView.

    Returns full invoice data including line_items, vat_breakdown,
    recipient_snapshot, and related order numbers.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    invoice = get_object_or_404(Invoice, pk=invoice_id, tenant=tenant)

    snapshot = invoice.recipient_snapshot or {}
    order_numbers = list(invoice.orders.values_list("order_number", flat=True))
    order_refs = list(invoice.orders.values("id", "order_number"))

    data = (
        _reminder_fields(invoice, tenant, date.today())
        | _invoice_status_fields(invoice)
        | {
            "id": invoice.pk,
            "invoice_number": invoice.invoice_number,
            "customer_name": _get_customer_name(snapshot),
            "invoice_date": invoice.invoice_date.isoformat(),
            "due_date": invoice.due_date.isoformat(),
            "total_excl_vat": str(invoice.total_excl_vat),
            "total_vat": str(invoice.total_vat),
            "total_incl_vat": str(invoice.total_incl_vat),
            "is_paid": invoice.is_paid,
            "is_credit_note": invoice.is_credit_note,
            "credit_for_number": (
                invoice.credit_for.invoice_number
                if invoice.credit_for_id and invoice.credit_for
                else ""
            ),
            "correction_reason": invoice.correction_reason,
            "has_pdf": invoice.has_pdf,
            "paid_at": invoice.paid_at.isoformat() if invoice.paid_at else None,
            "sent_at": invoice.sent_at.isoformat() if invoice.sent_at else None,
            "line_items": invoice.line_items,
            "vat_breakdown": invoice.vat_breakdown,
            "recipient_snapshot": snapshot,
            "order_numbers": order_numbers,
            "orders": order_refs,
            "reminder_count": invoice.reminder_count,
            "last_reminder_sent_at": (
                invoice.last_reminder_sent_at.isoformat() if invoice.last_reminder_sent_at else None
            ),
            "recipient_email": snapshot.get("email", ""),
            "accounting_sync_status": invoice.accounting_sync_status,
            "accounting_synced_at": (
                invoice.accounting_synced_at.isoformat() if invoice.accounting_synced_at else None
            ),
        }
    )

    return JsonResponse(data)


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def invoice_mark_paid(request: HttpRequest, invoice_id: int) -> JsonResponse:
    """Mark an invoice as paid."""
    tenant = request.tenant  # type: ignore[attr-defined]
    invoice = get_object_or_404(Invoice, pk=invoice_id, tenant=tenant)

    if invoice.is_credit_note:
        return JsonResponse(
            {"error": _("Een creditfactuur zet u op terugbetaald, niet op betaald.")}, status=400
        )
    if invoice.is_paid:
        return JsonResponse({"error": _("Factuur is al gemarkeerd als betaald.")}, status=400)

    invoice.is_paid = True
    invoice.paid_at = timezone.now()
    invoice.save(update_fields=["is_paid", "paid_at", "updated_at"])

    logger.info(
        "invoice_marked_paid",
        extra={"invoice_id": invoice.pk, "invoice_number": invoice.invoice_number},
    )

    log_activity(
        tenant=tenant,
        actor=request.user,
        action="invoice_paid",
        target_type="invoice",
        target_id=invoice.pk,
        target_label=invoice.invoice_number,
        request=request,
    )

    return JsonResponse({"ok": True, "status": "betaald"})


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def invoice_send(request: HttpRequest, invoice_id: int) -> JsonResponse:
    """Send invoice email (with optional force resend)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    invoice = get_object_or_404(Invoice, pk=invoice_id, tenant=tenant)

    snapshot = invoice.recipient_snapshot or {}
    recipient_email = snapshot.get("email", "")
    if not recipient_email:
        return JsonResponse({"error": _("Geen e-mailadres gevonden in klantgegevens.")}, status=400)

    force = request.GET.get("force") == "true"

    if invoice.sent_at and not force:
        return JsonResponse(
            {
                "already_sent": True,
                "sent_at": invoice.sent_at.isoformat(),
                "recipient_email": recipient_email,
            }
        )

    from orders.services.invoice_email import send_credit_note_email, send_invoice_email

    try:
        if invoice.is_credit_note:
            original_number = (
                invoice.credit_for.invoice_number if invoice.credit_for is not None else ""
            )
            correction_lines = [
                {
                    "description": f"{item['product_name']} ({item['quantity']}x)",
                    "amount": item["line_total"],
                }
                for item in (invoice.line_items or [])
                if not item.get("is_shipping")
            ]
            success = send_credit_note_email(invoice, original_number, correction_lines)
        else:
            success = send_invoice_email(invoice)
    except Exception:
        logger.exception(
            "invoice_send_view_crashed",
            extra={"invoice_id": invoice.pk, "invoice_number": invoice.invoice_number},
        )
        return JsonResponse(
            {"error": _("Versturen mislukt door een serverfout. Check de logs.")},
            status=500,
        )
    if not success:
        return JsonResponse(
            {"error": _("E-mail kon niet verstuurd worden. Probeer het later opnieuw.")},
            status=500,
        )

    log_activity(
        tenant=tenant,
        actor=request.user,
        action="invoice_sent",
        target_type="invoice",
        target_id=invoice.pk,
        target_label=invoice.invoice_number,
        request=request,
    )

    if invoice.sent_at and force:
        logger.info(
            "invoice_resent",
            extra={"invoice_id": invoice.pk, "invoice_number": invoice.invoice_number},
        )

    invoice.refresh_from_db()
    return JsonResponse(
        {
            "success": True,
            "sent_at": invoice.sent_at.isoformat() if invoice.sent_at else None,
            "recipient_email": recipient_email,
        }
    )


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def invoice_send_reminder(request: HttpRequest, invoice_id: int) -> JsonResponse:
    """Send payment reminder for an invoice."""
    tenant = request.tenant  # type: ignore[attr-defined]
    invoice = get_object_or_404(Invoice, pk=invoice_id, tenant=tenant)

    status = invoice.status
    if status not in ("sent", "overdue"):
        return JsonResponse(
            {"error": _("Herinneringen kunnen alleen verstuurd worden voor openstaande facturen.")},
            status=400,
        )

    # Zelfde verzendpad als de automaat (mail-queue), zodat een handmatige
    # herinnering de ladder netjes opschuift in plaats van ernaast te lopen.
    from orders.services.invoice_reminders import next_reminder_stage, send_reminder

    try:
        success = send_reminder(invoice, next_reminder_stage(invoice), actor=request.user)
    except Exception:
        logger.exception(
            "invoice_send_reminder_view_crashed",
            extra={"invoice_id": invoice.pk, "invoice_number": invoice.invoice_number},
        )
        return JsonResponse(
            {"error": _("Herinnering mislukt door een serverfout. Check de logs.")},
            status=500,
        )
    if not success:
        return JsonResponse(
            {"error": _("Herinnering kon niet verstuurd worden. Probeer het later opnieuw.")},
            status=500,
        )

    invoice.refresh_from_db()
    return JsonResponse(
        {
            "success": True,
            "reminder_count": invoice.reminder_count,
            "last_reminder_sent_at": (
                invoice.last_reminder_sent_at.isoformat() if invoice.last_reminder_sent_at else None
            ),
        }
    )


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def invoice_send_dunning(request: HttpRequest, invoice_id: int) -> JsonResponse:
    """Verstuur de klaargezette aanmaning; alleen op uitdrukkelijke opdracht.

    Dit is het enige punt in de ladder waar een mens moet handelen. De automaat
    zet de aanmaning klaar (``dunning_ready_at``), maar verstuurt hem nooit: de
    toon is formeel genoeg dat een verkeerd moment een klantrelatie kost.
    Fail-closed op alle drie de voorwaarden, niet alleen op de knop die de UI
    toont.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    invoice = get_object_or_404(Invoice, pk=invoice_id, tenant=tenant)

    if invoice.is_paid:
        return JsonResponse(
            {"error": _("Deze factuur is al betaald; er gaat geen aanmaning uit.")},
            status=400,
        )
    if invoice.is_credit_note:
        return JsonResponse(
            {"error": _("Een creditfactuur krijgt geen aanmaning.")},
            status=400,
        )
    if invoice.dunning_ready_at is None:
        return JsonResponse(
            {"error": _("Er staat nog geen aanmaning klaar voor deze factuur.")},
            status=400,
        )
    if invoice.dunning_sent_at is not None:
        return JsonResponse(
            {"error": _("De aanmaning is al verstuurd.")},
            status=400,
        )

    from orders.services.invoice_reminders import DUNNING_STAGE, send_reminder

    try:
        success = send_reminder(invoice, DUNNING_STAGE, actor=request.user)
    except Exception:
        logger.exception(
            "invoice_send_dunning_view_crashed",
            extra={"invoice_id": invoice.pk, "invoice_number": invoice.invoice_number},
        )
        return JsonResponse(
            {"error": _("Aanmaning mislukt door een serverfout. Check de logs.")},
            status=500,
        )
    if not success:
        return JsonResponse(
            {"error": _("Aanmaning kon niet verstuurd worden. Probeer het later opnieuw.")},
            status=500,
        )

    invoice.refresh_from_db()
    return JsonResponse(
        {
            "success": True,
            "dunning_sent_at": (
                invoice.dunning_sent_at.isoformat() if invoice.dunning_sent_at else None
            ),
        }
    )


@require_GET
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def invoice_pending_api(request: HttpRequest) -> JsonResponse:
    """Return orders ready for invoicing, grouped by customer."""
    tenant = request.tenant  # type: ignore[attr-defined]

    pending_orders = (
        # Single source: dezelfde selectie als de cron (billable), zodat paneel,
        # knop en cron per definitie dezelfde orders zien.
        Order.objects.billable(tenant)
        .select_related("customer")
        .order_by("customer__company_name", "customer__name", "pickup_date")
    )

    class _Bucket:
        __slots__ = ("customer_name", "order_count", "total", "orders")

        def __init__(self, customer_name: str) -> None:
            self.customer_name = customer_name
            self.order_count = 0
            self.total = 0.0
            self.orders: list[dict[str, str | int | None]] = []

    buckets: dict[int, _Bucket] = {}
    for order in pending_orders:
        cid = order.customer_id
        if cid not in buckets:
            name = order.customer.company_name or order.customer.name
            buckets[cid] = _Bucket(name)
        b = buckets[cid]
        b.order_count += 1
        b.total += float(order.total)
        b.orders.append(
            {
                "id": order.pk,
                "order_number": order.order_number,
                "date": (order.pickup_date or order.order_date.date()).isoformat(),
                "total": str(order.total),
            }
        )

    sorted_buckets = sorted(buckets.values(), key=lambda b: b.customer_name)
    items = [
        {
            "customer_name": b.customer_name,
            "order_count": b.order_count,
            "total": f"{b.total:.2f}",
            "orders": b.orders,
        }
        for b in sorted_buckets
    ]
    grand_total = sum(b.total for b in sorted_buckets)

    return JsonResponse(
        {
            "items": items,
            "customer_count": len(items),
            "order_count": sum(b.order_count for b in sorted_buckets),
            "grand_total": f"{grand_total:.2f}",
        }
    )


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def invoice_generate_all(request: HttpRequest) -> JsonResponse:
    """Bulk-generate draft invoices for all customers with outstanding orders."""
    from orders.services.invoice_schedule import calculate_next_invoice_date
    from orders.services.invoice_service import create_collected_invoice

    tenant = request.tenant  # type: ignore[attr-defined]

    # Find all customers with outstanding on-account orders (single source: billable)
    outstanding_orders = Order.objects.billable(tenant).select_related("customer")

    # Group by customer
    customers: dict[int, list[Order]] = {}
    for order in outstanding_orders.order_by("customer_id", "pickup_date"):
        customers.setdefault(order.customer_id, []).append(order)

    if not customers:
        return JsonResponse({"created": 0, "total_amount": "0.00", "invoices": []})

    invoices_created: list[dict[str, str | int]] = []
    total_amount: float = 0

    for customer_id, order_list in customers.items():
        invoice = create_collected_invoice(order_list, tenant)
        total_amount += float(invoice.total_incl_vat)
        invoices_created.append(
            {
                "invoice_id": invoice.pk,
                "invoice_number": invoice.invoice_number,
                "customer_name": str(order_list[0].customer),
                "total": str(invoice.total_incl_vat),
                "order_count": len(order_list),
            }
        )

        # Update account scheduling
        account = CustomerAccount.objects.filter(customer_id=customer_id, tenant=tenant).first()
        if account:
            account.last_invoiced_at = timezone.now()
            if account.invoice_frequency != "manual":
                account.next_invoice_date = calculate_next_invoice_date(
                    account.invoice_frequency,
                    tenant.invoice_day_of_week,
                    from_date=date.today(),
                )
            account.save(update_fields=["last_invoiced_at", "next_invoice_date", "updated_at"])

    # Create alert
    from alerts.services import AlertService

    count = len(invoices_created)
    title = f"{count} {'facturen' if count > 1 else 'factuur'} klaar om te versturen"
    message = (
        f"Er {'zijn' if count > 1 else 'is'} {count} "
        f"{'conceptfacturen' if count > 1 else 'conceptfactuur'} aangemaakt."
    )
    AlertService.create(
        tenant=tenant,
        alert_type="invoice_drafts",
        title=title,
        message=message,
        link="/orders/facturen/",
    )

    return JsonResponse(
        {
            "created": count,
            "total_amount": f"{total_amount:.2f}",
            "invoices": invoices_created,
        }
    )


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def invoice_retry_sync(request: HttpRequest, invoice_id: int) -> JsonResponse:
    """Retry accounting sync for a specific invoice."""
    tenant = request.tenant  # type: ignore[attr-defined]
    invoice = get_object_or_404(Invoice, pk=invoice_id, tenant=tenant)

    invoice.reset_sync()

    from orders.services.accounting_sync import sync_invoice

    sync_invoice(invoice)
    invoice.refresh_from_db(fields=["accounting_sync_status", "accounting_synced_at"])

    return JsonResponse(
        {
            "accounting_sync_status": invoice.accounting_sync_status,
            "accounting_synced_at": (
                invoice.accounting_synced_at.isoformat() if invoice.accounting_synced_at else None
            ),
        }
    )
