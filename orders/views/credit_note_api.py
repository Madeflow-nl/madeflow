"""JSON-endpoints voor creditfacturen: aanmaken, terugbetalen, verversen, route vooraf.

Alleen HTTP: input via de forms in ``orders/forms_credit_note.py`` (ADR-0002), de
logica zit in ``orders/services/credit_refund_service.py`` en ``credit_refund_route.py``.
Zie ``docs/features/creditfactuur-terugstorten.md``.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from core.constants import INVOICE_STATUS_BADGE_CLASSES, INVOICE_STATUS_LABELS
from core.exceptions import InvoiceValidationError
from core.mixins import role_required
from core.models import TenantStaff
from orders.forms_credit_note import (
    CREDIT_REFUND_ACTION_REFUNDED,
    CreditNoteCreateForm,
    CreditRefundActionForm,
)
from orders.models import Invoice
from orders.services.credit_note_service import preview_credit_note_total
from orders.services.credit_refund_route import (
    CreditRefundRoute,
    earlier_refunded_amount,
    preview_credit_refund_route,
)
from orders.services.credit_refund_service import (
    CreditRefundActionError,
    create_credit_note_with_refund,
    mark_credit_refunded,
    retry_credit_refund,
)
from orders.services.credit_refund_sync import refresh_credit_refund
from orders.services.credit_refund_text import mail_credit_note


def _amount_display(amount: Decimal) -> str:
    return f"{abs(amount):.2f}".replace(".", ",")


def _route_payload(route: CreditRefundRoute, amount: Decimal) -> dict[str, Any]:
    return {
        "is_mollie": route.is_mollie,
        "reason": route.reason,
        "amount_display": _amount_display(amount),
    }


def _status_payload(credit_note: Invoice) -> dict[str, Any]:
    status = credit_note.status
    return {
        "status": status,
        "status_label": str(INVOICE_STATUS_LABELS.get(status, status)),
        "status_badge_class": INVOICE_STATUS_BADGE_CLASSES.get(status, "badge--neutral"),
        "refunded_at": credit_note.refunded_at.isoformat() if credit_note.refunded_at else None,
    }


def _json_body(request: HttpRequest) -> dict[str, Any] | None:
    try:
        body = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return None
    return body if isinstance(body, dict) else None


def _form_error(form: Any) -> str:
    for errors in form.errors.values():
        return str(errors[0])
    return _("Ongeldige invoer.")


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def credit_note_create(request: HttpRequest, invoice_id: int) -> JsonResponse:
    """Maak een creditfactuur, start de terugbetaling en mail hem als het vinkje aan staat."""
    tenant = request.tenant  # type: ignore[attr-defined]
    original = get_object_or_404(Invoice, pk=invoice_id, tenant=tenant)
    body = _json_body(request)
    if body is None:
        return JsonResponse({"error": _("Ongeldige JSON.")}, status=400)
    form = CreditNoteCreateForm(data=body)
    if not form.is_valid():
        return JsonResponse({"error": _form_error(form)}, status=400)
    try:
        credit_note, route, is_new = create_credit_note_with_refund(
            original,
            form.cleaned_data["corrections"],
            reason=form.cleaned_data["reason"],
            actor=request.user,
        )
    except InvoiceValidationError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    # Dubbel ingediend: de eerste verzending heeft de mail al gedaan.
    mail_sent = (
        is_new
        and form.cleaned_data["send_mail"]
        and mail_credit_note(credit_note, actor=request.user)
    )
    return JsonResponse(
        {
            "success": True,
            "credit_note_id": credit_note.pk,
            "credit_note_url": reverse("orders:invoice_detail", args=[credit_note.pk]),
            "mail_sent": bool(mail_sent),
            "route": _route_payload(route, credit_note.total_incl_vat),
        }
        | _status_payload(credit_note)
    )


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def credit_note_route_preview(request: HttpRequest, invoice_id: int) -> JsonResponse:
    """Bedrag en route vóór de bakker op "Maak creditfactuur" klikt.

    POST met dezelfde correcties als het aanmaken; het bedrag rekent de server uit
    met dezelfde berekening als de echte creditfactuur. Slaat niets op.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    original = get_object_or_404(Invoice, pk=invoice_id, tenant=tenant, is_credit_note=False)
    form = CreditNoteCreateForm(data=_json_body(request) or {})
    if not form.is_valid():
        return JsonResponse({"error": _form_error(form)}, status=400)
    try:
        amount = abs(preview_credit_note_total(original, form.cleaned_data["corrections"]))
    except InvoiceValidationError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    route = preview_credit_refund_route(original, amount)
    has_email = bool((original.recipient_snapshot or {}).get("email"))
    earlier = earlier_refunded_amount(original)
    return JsonResponse(
        _route_payload(route, amount)
        | {
            "has_email": has_email,
            # Vooraf zichtbaar voor de bakker; de klantmail blijft gewoon duidelijk.
            "earlier_refunded_display": _amount_display(earlier) if earlier else "",
        }
    )


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def credit_refund_action(request: HttpRequest, invoice_id: int) -> JsonResponse:
    """ "Terugbetaald" / "Zelf overgemaakt" of "Opnieuw proberen" op een creditfactuur."""
    tenant = request.tenant  # type: ignore[attr-defined]
    credit_note = get_object_or_404(Invoice, pk=invoice_id, tenant=tenant, is_credit_note=True)
    form = CreditRefundActionForm(data=_json_body(request) or {})
    if not form.is_valid():
        return JsonResponse({"error": _form_error(form)}, status=400)
    try:
        if form.cleaned_data["action"] == CREDIT_REFUND_ACTION_REFUNDED:
            mark_credit_refunded(credit_note, actor=request.user)
        else:
            retry_credit_refund(credit_note, actor=request.user)
    except CreditRefundActionError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse({"success": True} | _status_payload(credit_note))


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def credit_refund_refresh(request: HttpRequest, invoice_id: int) -> JsonResponse:
    """Knop "Status verversen": de terugstorting nu bij Mollie navragen."""
    tenant = request.tenant  # type: ignore[attr-defined]
    credit_note = get_object_or_404(Invoice, pk=invoice_id, tenant=tenant, is_credit_note=True)
    refresh_credit_refund(credit_note)
    credit_note.refresh_from_db(fields=["refunded_at"])
    return JsonResponse({"success": True} | _status_payload(credit_note))
