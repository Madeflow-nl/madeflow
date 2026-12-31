"""Demo email-endpoint voor de marketing-tour.

Verstuurt een email-template naar het opgegeven adres met data van een
demo-order, slaat het adres op als `DemoLead`. Alleen actief op tenants
met `is_demo=True`. Per IP gerate-limit op 5 per uur.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from django.conf import settings
from django_ratelimit.decorators import ratelimit
from rest_framework import status as http_status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.response import Response

from core.logging import get_logger
from core.models import DemoLead
from orders.models import Order, OrderCreatedVia

logger = get_logger(__name__)


@ratelimit(key="ip", rate="5/h", method="POST", block=True)  # type: ignore[untyped-decorator]
@api_view(["POST"])  # type: ignore[untyped-decorator]
@authentication_classes([])  # type: ignore[untyped-decorator]
@permission_classes([])  # type: ignore[untyped-decorator]
def demo_send_email(request: Any) -> Response:
    """Send a demo email template to the visitor's address and save as lead."""
    from api.serializers.demo_email import DemoSendEmailSerializer
    from notifications.context import (
        build_baking_reminder_context,
        build_order_cancelled_context,
        build_order_confirmation_context,
        build_order_shipped_context,
        build_ready_for_pickup_context,
        build_review_google_context,
        build_review_rating_context,
    )
    from notifications.context.verzendmails import build_order_ingepakt_context
    from notifications.services import send_email

    tenant = request.tenant
    if not tenant or not tenant.is_demo:
        return Response(status=http_status.HTTP_404_NOT_FOUND)

    serializer = DemoSendEmailSerializer(data=request.data)
    if not serializer.is_valid():
        first_error = next(iter(serializer.errors.values()))[0]
        return Response({"error": str(first_error)}, status=http_status.HTTP_400_BAD_REQUEST)

    data = serializer.validated_data
    email = data["email"]
    template_key = data["template"]
    name = data["name"]

    # Template mapping: key -> (context_builder, template_path, required_status)
    TEMPLATE_MAP: dict[str, tuple[Callable[..., dict[str, Any]], str, str | None]] = {
        "order_confirmation": (
            build_order_confirmation_context,
            "emails/order_confirmed_pickup.html",
            None,
        ),
        "ready_for_pickup": (
            build_ready_for_pickup_context,
            "emails/ready_for_pickup.html",
            "ready_pickup",
        ),
        "baking_reminder": (
            build_baking_reminder_context,
            "emails/baking_reminder.html",
            None,
        ),
        "order_shipped": (
            build_order_shipped_context,
            "emails/order_shipped.html",
            "ready_shipping",
        ),
        "order_ingepakt": (
            build_order_ingepakt_context,
            "emails/order_ingepakt.html",
            None,
        ),
        "order_cancelled": (
            build_order_cancelled_context,
            "emails/order_cancelled.html",
            "cancelled",
        ),
        "review_google": (
            build_review_google_context,
            "emails/review_request_google.html",
            "completed",
        ),
        "review_rating": (
            build_review_rating_context,
            "emails/review_request_rating.html",
            "completed",
        ),
    }

    message = data["message"]

    # ── Lead-only sources (no email template needed) ──
    LEAD_ONLY_SOURCES = {"support_chat", "cta_interest"}

    if template_key in LEAD_ONLY_SOURCES:
        if template_key == "support_chat" and not message:
            return Response(
                {"error": "Bericht is verplicht."},
                status=http_status.HTTP_400_BAD_REQUEST,
            )
        lead, _created = DemoLead.objects.get_or_create(
            email=email,
            source=template_key,
            tenant=tenant,
            defaults={
                "name": name,
                "message": message,
            },
        )
        if not _created and message:
            lead.message = message
            lead.save(update_fields=["message"])

        # Notify owner via plain email
        from django.core.mail import send_mail

        notify_email: str = getattr(settings, "LANDING_NOTIFY_EMAIL", "")
        if notify_email:
            subject = (
                f"Demo support vraag van {email}"
                if template_key == "support_chat"
                else f"Demo interesse van {email}"
            )
            body_parts = [f"Email: {email}"]
            if name:
                body_parts.append(f"Bakkerij: {name}")
            if message:
                body_parts.append(f"\nBericht:\n{message}")
            send_mail(
                subject=subject,
                message="\n".join(body_parts),
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[notify_email],
                fail_silently=True,
            )
        return Response({"ok": True})

    # ── Email template flow ──
    if template_key not in TEMPLATE_MAP:
        return Response(
            {"error": f"Onbekend template: {template_key}"},
            status=http_status.HTTP_400_BAD_REQUEST,
        )

    context_builder, template_path, required_status = TEMPLATE_MAP[template_key]

    # Find suitable demo order for context. Voor de bevestiging bij voorkeur de nette
    # showcase-order (DEMO-BEVESTIGING: variant + tekst + optie + opmerking), zodat de
    # rondleiding-mail net zo verzorgd is als de bevestigingspagina.
    # Alleen voorbeeldorders uit de seed: een bestelling van een bezoeker (webshop) gaat
    # nooit naar een ander mailadres, ook niet als de showcase-order ontbreekt.
    order_qs = (
        Order.objects.filter(tenant=tenant, order_number__startswith="DEMO-")
        .exclude(created_via=OrderCreatedVia.WEBSHOP)
        .select_related("customer", "pickup_location", "tenant")
    )
    if required_status:
        order_qs = order_qs.filter(status=required_status)
    demo_order = None
    if template_key == "order_confirmation":
        from core.demo_utils import SHOWCASE_ORDER_NUMBER

        demo_order = order_qs.filter(order_number=SHOWCASE_ORDER_NUMBER).first()
    if demo_order is None:
        demo_order = order_qs.first()

    if not demo_order:
        return Response(
            {"error": "Geen demo-order beschikbaar."},
            status=http_status.HTTP_400_BAD_REQUEST,
        )

    # Save lead (idempotent)
    DemoLead.objects.get_or_create(
        email=email,
        source=template_key,
        tenant=tenant,
        defaults={
            "name": name,
            "message": message,
        },
    )

    # Build context and send
    try:
        context = context_builder(demo_order)
        # Personaliseer de aanhef naar de bezoeker (de showcase-order zelf draagt een
        # neutrale naam); alleen als er een naam is meegegeven.
        visitor_name = (request.data.get("name") or "").strip()
        if visitor_name and template_key == "order_confirmation":
            voornaam = visitor_name.split()[0]
            context["voornaam"] = voornaam
            context["subject"] = f"Je bestelling is gelukt, {voornaam}!"
        send_email(
            template_name=template_path,
            context=context,
            recipient_email=email,
            # Vaste MadeFlow-afzender: demo-mail gaat niet vanaf het (ongeconfigureerde)
            # verzenddomein van de demo-tenant, maar vanaf één geverifieerd MadeFlow-adres.
            from_email=getattr(settings, "DEMO_FROM_EMAIL", "") or None,
            tenant=tenant,
            order=demo_order,
            email_type=template_key,
            order_id=demo_order.pk,
        )
    except Exception:
        logger.exception("demo_email_send_failed", template=template_key)
        return Response(
            {"error": "Email kon niet worden verstuurd."},
            status=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    return Response({"ok": True})
