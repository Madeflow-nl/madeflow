"""Kassa-API voor de laatste pinbon van dit toestel (CCV_9a).

Alleen HTTP: de bon en de herdruk komen uit ``payments.pin_receipts``. De tekst komt van de
aanbieder en gaat ongewijzigd terug; hij komt in geen log.
"""

from __future__ import annotations

import json
from typing import Any

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods

from core.mixins import role_required
from core.models import TenantStaff
from core.services.activity_log import log_activity
from kassa.models import KassaTrustedDevice
from kassa.serializers import PinReceiptSerializer
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE, get_active_device
from payments.models import PinReceipt
from payments.pin_receipts import pin_questions, receipt_of_last_pin, receipt_text


def _device(request: HttpRequest) -> KassaTrustedDevice | None:
    tenant = request.tenant  # type: ignore[attr-defined]
    token = request.COOKIES.get(DEVICE_TOKEN_COOKIE, "")
    return get_active_device(tenant, token) if token else None


def _last_receipt(request: HttpRequest, device: KassaTrustedDevice) -> PinReceipt | None:
    terminal = device.selected_terminal
    if terminal is None:
        return None
    return receipt_of_last_pin(request.tenant, terminal.mollie_terminal_id)  # type: ignore[attr-defined]


def _body(receipt: PinReceipt, kind: str, *, duplicate: bool) -> dict[str, Any] | None:
    text = receipt_text(receipt, kind, duplicate=duplicate)
    if not text:
        return None
    return {
        "kind": kind,
        "text": text,
        "duplicate": duplicate,
        "created_at": receipt.created_at.isoformat(),
        "print_customer_receipt": receipt.print_customer_receipt,
        "ask_customer_identification": receipt.ask_customer_identification,
        "ask_customer_signature": receipt.ask_customer_signature,
        "ask_merchant_signature": receipt.ask_merchant_signature,
        # Dezelfde vragen als in de statuscheck, voor als dat ene antwoord verloren ging.
        "questions": pin_questions(receipt),
    }


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET"])
def pin_receipt(request: HttpRequest) -> JsonResponse:
    """De bon van de laatste pin op de terminal van dit toestel; ``null`` als die er niet is."""
    device = _device(request)
    if device is None:
        return JsonResponse({"detail": gettext("Geen vertrouwd toestel.")}, status=400)
    query = PinReceiptSerializer(data=request.GET)
    if not query.is_valid():
        return JsonResponse({"detail": query.errors}, status=400)
    receipt = _last_receipt(request, device)
    body = _body(receipt, query.validated_data["kind"], duplicate=False) if receipt else None
    return JsonResponse({"receipt": body})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def pin_receipt_reprint(request: HttpRequest) -> JsonResponse:
    """Herdruk van de laatste pinbon: dezelfde tekst met het duplicaatwoord op regel 1."""
    tenant = request.tenant  # type: ignore[attr-defined]
    device = _device(request)
    if device is None:
        return JsonResponse({"detail": gettext("Geen vertrouwd toestel.")}, status=400)
    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)
    serializer = PinReceiptSerializer(data=payload)
    if not serializer.is_valid():
        return JsonResponse({"detail": serializer.errors}, status=400)
    kind = serializer.validated_data["kind"]
    receipt = _last_receipt(request, device)
    body = _body(receipt, kind, duplicate=True) if receipt else None
    if receipt is not None and body is not None:
        log_activity(
            tenant=tenant,
            actor=request.user,
            action="kassa_pinbon_herdruk",
            target_type="payment",
            target_id=receipt.payment_id,
            target_label=device.label or str(device),
            changes={"soort": kind},
            request=request,
        )
    return JsonResponse({"receipt": body})
