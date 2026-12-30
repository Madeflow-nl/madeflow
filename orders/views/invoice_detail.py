"""Invoice detail page view."""

from __future__ import annotations

from typing import Any

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from core.constants import INVOICE_STATUS_BADGE_CLASSES, INVOICE_STATUS_LABELS
from core.logging import get_logger
from core.mixins import role_required
from core.models import TenantStaff
from orders.models import Invoice
from orders.services.accounting_sync_errors import get_latest_sync_error
from orders.services.credit_refund_text import credit_refund_detail
from orders.services.factuur_orders import factuur_orders
from orders.services.invoice_pay_page import build_invoice_pay_url, invoice_pay_page_available

logger = get_logger(__name__)

# Eén bron voor factuurstatus-labels en -badges (core/constants.py). Deze module
# had een eigen kopie met afwijkende woorden ("Verlopen" i.p.v. "Te laat"),
# waardoor dezelfde factuur op het detail anders heette dan op het klantprofiel.
STATUS_LABELS = INVOICE_STATUS_LABELS
STATUS_BADGE_CLASSES = INVOICE_STATUS_BADGE_CLASSES


def _parse_line_items(raw: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Parse line_items JSON with defensive fallbacks. Skips order_header entries."""
    if not raw:
        return []
    items: list[dict[str, Any]] = []
    for item in raw:
        if item.get("type") == "order_header":
            continue
        tax_rate = item.get("tax_rate", "0")
        try:
            tax_pct = float(tax_rate) * 100
        except (ValueError, TypeError):
            tax_pct = 0.0
        items.append(
            {
                "product_name": item.get("product_name", ""),
                "quantity": item.get("quantity", 0),
                "unit_price": item.get("unit_price", "0.00"),
                "tax_rate_display": f"{tax_pct:g}%",
                "line_total": item.get("line_total", "0.00"),
            }
        )
    return items


def _parse_order_groups(raw: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Parse line_items into order groups for verzamelfactuur display."""
    if not raw:
        return []
    groups: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for item in raw:
        if item.get("type") == "order_header":
            current = {
                "order_number": item.get("order_number", ""),
                "order_date": item.get("order_date", ""),
                "order_total": item.get("order_total", "0.00"),
                "items": [],
            }
            groups.append(current)
        elif current is not None:
            if item.get("is_shipping"):
                continue
            tax_rate = item.get("tax_rate", "0")
            try:
                tax_pct = float(tax_rate) * 100
            except (ValueError, TypeError):
                tax_pct = 0.0
            current["items"].append(
                {
                    "product_name": item.get("product_name", ""),
                    "quantity": item.get("quantity", 0),
                    "unit_price": item.get("unit_price", "0.00"),
                    "tax_rate_display": f"{tax_pct:g}%",
                    "line_total": item.get("line_total", "0.00"),
                }
            )
    return groups


def _parse_vat_breakdown(raw: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Parse vat_breakdown JSON with defensive fallbacks."""
    if not raw:
        return []
    return [
        {
            "rate_display": entry.get("rate_display", ""),
            "base": entry.get("base", "0.00"),
            "amount": entry.get("amount", "0.00"),
        }
        for entry in raw
    ]


def _parse_recipient(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Parse recipient_snapshot JSON with defensive fallbacks."""
    if not raw:
        return {}
    company = raw.get("company", "")
    person = raw.get("person", "")
    return {
        "company": company,
        "person": person,
        # Weergavenaam op één plek: het template hoeft geen fallback-ketting te
        # bouwen en een leeg snapshot laat de aanmaning-bevestiging niet stuk.
        "name": company or person or _("deze klant"),
        "email": raw.get("email", ""),
        "phone": raw.get("phone", ""),
        "address_lines": raw.get("address_lines", []),
        "vat_id": raw.get("vat_id", ""),
        "kvk_number": raw.get("kvk_number", ""),
    }


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def invoice_detail(request: HttpRequest, invoice_id: int) -> HttpResponse:
    """Render the invoice detail page."""
    tenant = request.tenant  # type: ignore[attr-defined]
    invoice = get_object_or_404(Invoice, pk=invoice_id, tenant=tenant)

    status = invoice.status
    # Een aanvullende factuur toont de bestelling van zijn origineel (aanvullende-factuur.md).
    orders = factuur_orders(invoice) if invoice.aanvulling_op_id else list(invoice.orders.all())
    credit_notes = list(getattr(invoice, "credit_notes", Invoice.objects.none()).all())

    order_groups = _parse_order_groups(invoice.line_items)
    is_multi_order = len(order_groups) > 1

    accounting_sync_error: str | None = None
    if invoice.accounting_sync_status in ("failed", "failed_permanent"):
        accounting_sync_error = get_latest_sync_error(invoice) or (
            _("Reden niet beschikbaar (geen logregel gevonden).")
        )

    context: dict[str, Any] = {
        "invoice": invoice,
        "status": status,
        "status_label": str(STATUS_LABELS.get(status, status)),
        "status_badge_class": STATUS_BADGE_CLASSES.get(status, "badge--neutral"),
        "line_items": _parse_line_items(invoice.line_items),
        "vat_breakdown": _parse_vat_breakdown(invoice.vat_breakdown),
        "recipient": _parse_recipient(invoice.recipient_snapshot),
        "orders": orders,
        "order_groups": order_groups,
        "is_multi_order": is_multi_order,
        "credit_notes": credit_notes,
        "credit_for": invoice.credit_for if invoice.is_credit_note else None,
        "aanvulling_op": invoice.aanvulling_op if invoice.aanvulling_op_id else None,
        "aanvullingen": list(invoice.aanvullingen.order_by("pk")),
        "first_order_id": orders[0].id if orders else None,
        "accounting_sync_error": accounting_sync_error,
        # Creditfactuur: wat er met het geld gebeurt en welke knop de bakker nodig heeft.
        "credit_refund": credit_refund_detail(invoice) if invoice.is_credit_note else None,
        # Leeg zodra er niets te betalen valt (betaald, creditnota, geen token):
        # de knop verschijnt dan server-side niet, niet alleen in JavaScript.
        "pay_page_url": (
            build_invoice_pay_url(invoice) if invoice_pay_page_available(invoice) else ""
        ),
    }
    return render(request, "orders/invoice_detail.html", context)


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def invoice_delete_draft(request: HttpRequest, invoice_id: int) -> JsonResponse:
    """Delete a draft invoice, reset linked orders, clean up PDF file."""
    tenant = request.tenant  # type: ignore[attr-defined]
    invoice = get_object_or_404(Invoice, pk=invoice_id, tenant=tenant)

    status = invoice.status
    if status != "draft":
        # Race condition: status changed between page load and POST
        if status in ("sent", "overdue", "paid", "final"):
            return JsonResponse(
                {"error": _("Status is gewijzigd sinds het laden van de pagina.")},
                status=409,
            )
        return JsonResponse(
            {"error": _("Alleen concepten kunnen verwijderd worden.")},
            status=400,
        )

    with transaction.atomic():
        orders = list(invoice.orders.all())
        first_order_id = orders[0].id if orders else None

        for order in orders:
            order.invoice = None
            order.save(update_fields=["invoice", "updated_at"])

        if invoice.pdf_file:
            invoice.pdf_file.delete(save=False)

        invoice_number = invoice.invoice_number
        invoice.delete()

    logger.info(
        "invoice_draft_deleted",
        extra={"invoice_number": invoice_number, "order_ids": [o.id for o in orders]},
    )

    if first_order_id:
        redirect_url = f"/orders/{first_order_id}/"
    else:
        redirect_url = "/orders/facturen/"

    return JsonResponse({"ok": True, "redirect_url": redirect_url})
