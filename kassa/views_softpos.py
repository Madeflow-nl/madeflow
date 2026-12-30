"""Terugkeer uit de CCV SoftPOS-app (PLAN_KASSA_HANDHELD COMMIT_17, Tap to Pay).

De app springt na de betaling terug naar ``/softpos/terug/?order=<id>&status=...``. Die status is
een signaal en nooit bewijs: deze pagina leest de uitkomst bij de server (dezelfde verversing als
``pin_status``). Een gemanipuleerde ``status=SUCCEEDED`` laat de bestelling dus open; twee keer
terugkeren, of terugkeren in een ander tabblad, verandert niets aan wat CCV zegt.
"""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_http_methods
from rest_framework import serializers

from core.logging import get_logger
from core.mixins import role_required
from core.models import TenantStaff
from kassa.services.checkout import qr_sale_state
from orders.models import Order
from payments.models import HAS_PROVIDER_REFERENCE_Q
from payments.services_terminal import POS_METHOD
from payments.terminal_providers import reference_of, refresh_pos_payment

logger = get_logger(__name__)


class SoftposTerugSerializer(serializers.Serializer):  # type: ignore[misc]
    """De terugkeer-URL: de order, en wat de app zei (alleen voor de log)."""

    order = serializers.IntegerField(min_value=1)
    status = serializers.CharField(required=False, allow_blank=True, max_length=20, default="")


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET"])
def softpos_terug(request: HttpRequest) -> HttpResponse:
    """Toon de uitkomst van een Tap to Pay-betaling zoals de server hem kent."""
    tenant = request.tenant  # type: ignore[attr-defined]
    vraag = SoftposTerugSerializer(data=request.GET)
    if not vraag.is_valid():
        raise Http404
    order = Order.objects.for_tenant(tenant).filter(pk=vraag.validated_data["order"]).first()
    if order is None:
        raise Http404
    # Alleen voor de log: wat de app zei, naast wat CCV zegt.
    signaal = vraag.validated_data["status"]
    open_pin = (
        order.payments.filter(HAS_PROVIDER_REFERENCE_Q, method=POS_METHOD, status="pending")
        .order_by("-created_at")
        .first()
    )
    if open_pin is not None and reference_of(open_pin):
        try:
            refresh_pos_payment(tenant, open_pin)
            order.refresh_from_db()
        except Exception:
            logger.exception("kassa_softpos_terug_refresh_failed", order_id=order.pk)
    state = qr_sale_state(order)
    logger.info("kassa_softpos_terug", order_id=order.pk, signaal=signaal, state=state)
    return render(
        request,
        "kassa/softpos_terug.html",
        {"state": state, "order_number": order.order_number or ""},
    )
