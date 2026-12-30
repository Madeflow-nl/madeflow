"""Eén canonieke annuleer-route voor orders, met optionele Mollie-refund.

Server-rendered: POST -> redirect naar orderdetail met messages.* feedback.
De parallel-route via ``update_order_status`` (statusdropdown) wordt expliciet
geblokkeerd in ``order_detail.py:update_order_status``.
"""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_http_methods

from core.logging import get_logger
from core.mixins import role_required
from core.models import TenantStaff
from orders.forms import CancelOrderForm
from orders.models import Order
from payments.refund_totals import (
    REFUNDABLE_ORDER_STATUSES,
    refund_summary,
    refundable_payments,
)

logger = get_logger(__name__)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@require_http_methods(["POST"])
def cancel_order(request: HttpRequest, order_id: int) -> HttpResponse:
    """Annuleer een order, optioneel met refund via Mollie.

    Form-validatie en cross-field rule "refund vereist paid Mollie-betaling"
    leven in :class:`orders.forms.CancelOrderForm`. De service-laag
    (``OrderCancelService.cancel``) heeft hetzelfde fail-closed vangnet.
    """
    from orders.services.order_cancel import OrderCancelService
    from orders.services.order_status import InvalidTransitionError

    tenant = request.tenant  # type: ignore[attr-defined]
    order = get_object_or_404(Order.objects.for_tenant(tenant), pk=order_id)

    form = CancelOrderForm(request.POST, tenant=tenant, order=order)
    if not form.is_valid():
        messages.error(request, form.errors.as_text())
        return redirect("orders:detail", order_id=order_id)

    reason: str = form.cleaned_data.get("reason", "")
    refund: bool = form.cleaned_data["refund"]

    refund_amount = refund_summary(order)["remaining"]

    try:
        svc = OrderCancelService()
        result = svc.cancel(
            order=order,
            actor=request.user if request.user.is_authenticated else None,
            reason=reason,
            refund=refund,
        )
    except InvalidTransitionError as e:
        messages.error(request, str(e))
        return redirect("orders:detail", order_id=order_id)
    except ValueError as e:
        # Fail-closed vangnet (ADR-0002 Regel 2) uit OrderCancelService of
        # RefundNotAllowedError vanuit PaymentService (demo-tenant guard).
        messages.error(request, str(e))
        return redirect("orders:detail", order_id=order_id)
    except Exception:
        logger.exception("cancel_order_failed", order_id=order_id)
        messages.error(request, "Er ging iets mis bij het annuleren.")
        return redirect("orders:detail", order_id=order_id)

    refund_error = result.get("refund_error")
    if refund and refund_error:
        messages.warning(
            request,
            f"Bestelling geannuleerd. Terugbetaling mislukt: {refund_error}. "
            "Probeer opnieuw via de orderdetailpagina.",
        )
    elif refund and refund_amount > 0:
        # Copy "in behandeling": Order.refunded_at wordt in COMMIT_3 pas door
        # de Mollie-webhook bevestigd. Tot die tijd is "in behandeling" de
        # eerlijke status, ook al zet de huidige refund_only hem nog vroeg.
        messages.success(
            request,
            "Bestelling geannuleerd. Terugbetaling van "
            f"€{refund_amount} is in behandeling bij Mollie.",
        )
    else:
        messages.success(request, "Bestelling geannuleerd.")

    return redirect("orders:detail", order_id=order_id)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@require_http_methods(["POST"])
def refund_sync(request: HttpRequest, order_id: int) -> HttpResponse:
    """Handmatige Mollie-refund-status synchronisatie voor pending refunds.

    Voor refunds die in ``queued`` of ``pending`` blijven hangen krijgt
    Mollie geen webhook getriggered (zie tripwire 2026-05-15). Deze knop
    in de orderdetail-pagina laat de bakker zelf een sync forceren.
    """
    from payments.refund_service import RefundService

    tenant = request.tenant  # type: ignore[attr-defined]
    order = get_object_or_404(Order.objects.for_tenant(tenant), pk=order_id)

    payments = refundable_payments(order)
    if not payments:
        messages.info(request, "Geen Mollie-betaling gevonden om te synchroniseren.")
        return redirect("orders:detail", order_id=order_id)

    try:
        changes = sum(
            RefundService(tenant=tenant).sync_from_mollie(payment) for payment in payments
        )
    except Exception as exc:
        logger.exception("refund_sync_view_failed", order_id=order_id)
        messages.error(request, f"Synchronisatie mislukt: {exc}")
        return redirect("orders:detail", order_id=order_id)

    if changes:
        messages.success(
            request,
            f"Refund-status bijgewerkt ({changes} wijziging{'en' if changes != 1 else ''}).",
        )
    else:
        messages.info(request, "Geen status-wijziging vanuit Mollie.")
    return redirect("orders:detail", order_id=order_id)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@require_http_methods(["POST"])
def retry_refund(request: HttpRequest, order_id: int) -> HttpResponse:
    """Handmatige refund-retry vanaf de orderdetail-pagina.

    Idempotent: roept ``OrderCancelService.refund_only`` aan. Als de order
    al ``refunded_at`` heeft, of er geen paid Mollie-payment is, geeft de
    service ``(False, None)`` terug en tonen we een neutrale messages.info.
    """
    from orders.services.order_cancel import OrderCancelService

    tenant = request.tenant  # type: ignore[attr-defined]
    order = get_object_or_404(Order.objects.for_tenant(tenant), pk=order_id)

    # Fail-closed vangnet naast de knop-gate in `_refund_status.html` (ADR-0002
    # regel 2). Een nieuwe terugbetaling hoort bij een bestelling die van tafel is.
    # Zonder deze grens stortte een POST op een gewone, opgehaalde bestelling het
    # hele bedrag terug. De check staat bewust hier en niet in `refund_only`: de
    # annuleerflow roept die aan voor de statustransitie, dus daar is de order nog
    # niet `cancelled`.
    if order.status not in REFUNDABLE_ORDER_STATUSES:
        messages.error(
            request,
            "Terugbetalen kan alleen bij een geannuleerde bestelling. "
            "Annuleer de bestelling eerst, dan kun je het bedrag terugstorten.",
        )
        return redirect("orders:detail", order_id=order_id)

    refund_amount = refund_summary(order)["retryable_amount"]

    svc = OrderCancelService()
    success, error = svc.refund_only(order, reason="Handmatige retry")

    if success and refund_amount > 0:
        messages.success(
            request,
            f"Terugbetaling van €{refund_amount} is in behandeling bij Mollie.",
        )
    elif error:
        messages.error(request, f"Terugbetaling mislukt: {error}")
    elif order.refunded_at is not None:
        messages.info(request, "Deze bestelling is al teruggestort.")
    else:
        messages.info(
            request,
            "Geen Mollie-betaling gevonden om terug te storten.",
        )

    return redirect("orders:detail", order_id=order_id)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@require_http_methods(["POST"])
def verschil_terugstorten(request: HttpRequest, order_id: int) -> JsonResponse:
    """Stort het te veel betaalde verschil terug na het verlagen van een bestelling.

    JSON voor de modal op orderdetail. De service rekent het bedrag opnieuw en
    weigert als het afwijkt van wat de bakker zag (409).
    """
    from orders.forms_refund_difference import RefundDifferenceForm
    from orders.services.verschil_terugstorten import (
        VerschilError,
        VerschilGewijzigdError,
        stort_verschil_terug,
    )

    tenant = request.tenant  # type: ignore[attr-defined]
    order = get_object_or_404(Order.objects.for_tenant(tenant), pk=order_id)
    form = RefundDifferenceForm(request.POST)
    if not form.is_valid():
        return JsonResponse({"ok": False, "error": "Ongeldig bedrag."}, status=400)
    try:
        resultaat = stort_verschil_terug(
            order, form.cleaned_data["bedrag"], door=request.user  # type: ignore[arg-type]
        )
    except VerschilGewijzigdError as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=409)
    except VerschilError as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=400)
    return JsonResponse(
        {
            "ok": True,
            "bedrag": f"{resultaat.bedrag:.2f}",
            "gestart": f"{resultaat.bedrag - resultaat.mislukt:.2f}",
            "mislukt": f"{resultaat.mislukt:.2f}",
            "fout": resultaat.fout,
        }
    )
