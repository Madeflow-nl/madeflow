from __future__ import annotations

import json

from django.apps import apps
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from core.logging import get_logger
from core.mixins import role_required
from core.models import TenantStaff

from .delivery_events import record_delivery_event
from .forms import DeadLetterListForm
from .models import EmailDeliveryLog, FailedOutboundEmail
from .provider_metadata import context_ref
from .webhook_service import (
    extract_sender_domain,
    resolve_tenant,
    verify_mailgun_signature,
)

logger = get_logger(__name__)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
def dead_letter_list_view(request: HttpRequest) -> HttpResponse:
    """Cross-klant lijst van niet-verzonden mails (dead-letters) + opnieuw-knop.

    Tenant-gescoped + alleen onopgelost; bereikbaar via het bel-alarm (COMMIT_5b).
    De order/klant per rij komt uit één batch-query (`context_ids` is JSON, geen
    FK -> geen `select_related`), zodat de lijst geen N+1 krijgt.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    queryset = (
        FailedOutboundEmail.objects.for_tenant(tenant)
        .filter(resolved_at__isnull=True)
        .order_by("-created_at")
    )

    form = DeadLetterListForm(request.GET)
    page_number = form.cleaned_data.get("page") if form.is_valid() else None
    page = Paginator(queryset, 25).get_page(page_number)

    order_ids = [oid for f in page.object_list if (oid := (f.context_ids or {}).get("order_id"))]
    from orders.models import Order

    orders_by_id = {
        order.pk: order
        for order in Order.objects.for_tenant(tenant)
        .filter(pk__in=order_ids)
        .select_related("customer")
    }
    rows = [
        {"failed": f, "order": orders_by_id.get((f.context_ids or {}).get("order_id"))}
        for f in page.object_list
    ]

    return render(
        request,
        "notifications/niet_verzonden_mail.html",
        {"page": page, "rows": rows},
    )


@csrf_exempt
@require_POST
def mailgun_webhook_view(request: HttpRequest) -> HttpResponse:
    """Receive and process Mailgun webhook events."""
    try:
        payload = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    # Verify signature
    signature_data = payload.get("signature", {})
    if not verify_mailgun_signature(signature_data):
        logger.warning("mailgun_webhook_invalid_signature")
        return JsonResponse({"error": "Forbidden"}, status=403)

    event_data = payload.get("event-data", {})
    event_id = event_data.get("id", "")

    if not event_id:
        return JsonResponse({"status": "ok"})

    user_variables = event_data.get("user-variables", {})

    # MadeFlow-postvak (platform-mail): geen tenant, eigen afleverstatus-pad.
    # Dunne aftakking; de mapping/update-logica leeft in platform_mail.
    platform_message_id = user_variables.get("platform_message_id")
    if platform_message_id:
        # platform_mail is een private app; zonder die app is er geen postvak om bij te werken.
        if apps.is_installed("platform_mail"):
            from platform_mail.services import apply_delivery_event

            apply_delivery_event(
                platform_message_id,
                event_data.get("event", ""),
                event_data.get("severity", ""),
            )
        return JsonResponse({"status": "ok"})

    # Resolve tenant
    envelope = event_data.get("envelope", {})
    sender = envelope.get("sender", "")
    sender_domain = extract_sender_domain(sender)

    tenant = resolve_tenant(user_variables, sender_domain)
    if not tenant:
        logger.warning(
            "mailgun_webhook_unknown_tenant",
            event_id=event_id,
            sender_domain=sender_domain,
        )
        return JsonResponse({"status": "ok"})

    # Map Mailgun event to our EventType
    event_name = event_data.get("event", "")
    severity = ""
    if event_name == "delivered":
        event_type = EmailDeliveryLog.EventType.DELIVERED
    elif event_name == "failed":
        severity = event_data.get("severity", "")
        if severity == "permanent":
            event_type = EmailDeliveryLog.EventType.PERMANENT_FAIL
        else:
            event_type = EmailDeliveryLog.EventType.TEMPORARY_FAIL
    elif event_name == "complained":
        event_type = EmailDeliveryLog.EventType.COMPLAINED
    else:
        # Unknown event type — accept but don't store
        return JsonResponse({"status": "ok"})

    # Extract delivery-status error info
    delivery_status = event_data.get("delivery-status", {})
    error_code = str(delivery_status.get("code", ""))
    error_message = delivery_status.get("message", "") or delivery_status.get("description", "")

    record_delivery_event(
        tenant=tenant,
        event_type=event_type,
        recipient_email=event_data.get("recipient", ""),
        sender_domain=sender_domain,
        email_type=user_variables.get("email_type", ""),
        order_id=user_variables.get("order_id") or None,
        invoice_id=user_variables.get("invoice_id") or None,
        mailgun_event_id=event_id,
        communication_context_ref=context_ref(user_variables),
        error_code=error_code,
        error_message=error_message,
        severity=severity,
    )

    return JsonResponse({"status": "ok"})
