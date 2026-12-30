"""
Email template rendering service for notifications.
"""

from __future__ import annotations

import html as html_lib
import re
import time
from collections.abc import Callable
from contextlib import nullcontext
from datetime import date
from email.utils import formataddr
from typing import TYPE_CHECKING, Any

from anymail.exceptions import AnymailRequestsAPIError
from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import DatabaseError
from django.template.loader import render_to_string
from django.urls import reverse

from alerts.services import AlertService
from core.constants import ALERT_TYPE_EMAIL_FAILED
from core.logging import get_logger
from notifications.context import (
    _build_brand_context,
    bevestiging_template,
    build_checkout_reminder_context,
    build_new_order_bakery_context,
    build_order_cancelled_context,
    build_order_confirmation_context,
    build_order_modified_context,
    build_order_shipped_context,
    build_payment_failed_context,
    build_payment_reminder_context,
    build_pickup_date_changed_context,
    build_pickup_location_changed_context,
    build_ready_for_pickup_context,
    build_review_google_context,
    build_review_rating_context,
)
from notifications.email_message import (
    _apply_tracking,
    _inline_email_logo,
)

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import Order

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Retry constants for Mailgun rate limits
# ---------------------------------------------------------------------------
_RETRY_MAX = 3
_RETRY_BASE_DELAY = 1.0  # seconds
_RETRY_STATUS_CODES = {420, 429}  # Mailgun rate limit / too many requests


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _get_from_email(tenant: Tenant) -> str:
    """Return ``bestelling@{base_domain}`` afgeleid van het verzenddomein.

    Leidt het From-adres af van het provider-agnostische ``sender_domain``
    (fallback ``mailgun_domain``), niet van ``tenant.domain``. Zo matchen
    SPF/DKIM altijd, ongeacht of ``tenant.domain`` gezet of geverifieerd is.
    Voor Postmark bepaalt dit From-domein tevens de routing (geen esp_extra).

    Met een eigen ``sender_domain`` gelden ook ``afzender_lokaal`` (in plaats van
    ``bestelling``) en ``afzender_naam`` (weergavenaam); zonder ``sender_domain`` of bij
    een ongeldige waarde blijft het From zoals hieronder (fail-closed).

    Examples:
        sender_domain = "mg.korenschoof.example"  -> "bestelling@korenschoof.example"
        sender_domain = "mg.koekenhuis.example"    -> "bestelling@koekenhuis.example"
        sender_domain leeg + mailgun_domain  -> afgeleid van mailgun_domain
        beide leeg                           -> DEFAULT_FROM_EMAIL
        sender_domain = "winkel.example", naam "Jan van Winkel De Hoek", lokaal "jan"
                                             -> "Jan van Winkel De Hoek <jan@winkel.example>"
    """
    if tenant.sender_domain:
        return _eigen_afzender(tenant, tenant.sender_domain.removeprefix("mg."))
    base_domain = tenant.mailgun_domain
    if base_domain:
        base = base_domain
        if base.startswith("mg."):
            base = base[3:]
        return f"bestelling@{base}"
    if tenant.domain:
        return f"bestelling@{tenant.domain}"
    return str(settings.DEFAULT_FROM_EMAIL)


def _eigen_afzender(tenant: Tenant, domein: str) -> str:
    """From op het eigen verzenddomein; ongeldig of gedeeld domein valt terug op ``bestelling@``."""
    from core.models.tenant import AFZENDER_LOKAAL_RE, AFZENDER_NAAM_RE

    lokaal = tenant.afzender_lokaal or "bestelling"
    naam = tenant.afzender_naam
    gedeeld = str(settings.SHARED_SENDER_DOMAIN or "").removeprefix("mg.").lower()
    if (
        not AFZENDER_LOKAAL_RE.match(lokaal)
        or not AFZENDER_NAAM_RE.match(naam)
        or (gedeeld and domein.lower() == gedeeld)
    ):
        # Ongeldig, of het gedeelde MadeFlow-domein (default van provision_tenant): geen eigen
        # afzender, nooit jan@<gedeeld domein>.
        lokaal, naam = "bestelling", ""
    adres = f"{lokaal}@{domein}"
    return formataddr((naam, adres)) if naam else adres


def _should_send_baker_email(tenant: Tenant) -> bool:
    """Check notification_preference: True if 'email' or 'both'."""
    return tenant.notification_preference in ("email", "both")


_PLAIN_LINK = re.compile(
    r'<a\b(?=[^>]*\bdata-plain-link\b)[^>]*\bhref="(?P<href>[^"]+)"[^>]*>(?P<text>.*?)</a>',
    flags=re.IGNORECASE | re.DOTALL,
)


# Elke andere link met een webadres: "tekst (adres)", zodat ook de tekstversie hem heeft.
_LINK = re.compile(
    r'<a\b[^>]*\bhref="(?P<href>https?://[^"]+)"[^>]*>(?P<text>.*?)</a>',
    flags=re.IGNORECASE | re.DOTALL,
)


def _link_als_tekst(match: re.Match[str]) -> str:
    """Zichtbare tekst plus adres; een link zonder tekst (logo) of met het adres als tekst blijft kort."""
    tekst = re.sub(r"<[^>]+>", "", match.group("text")).strip()
    adres = match.group("href")
    if not tekst:
        return ""
    if html_lib.unescape(tekst).rstrip("/") == html_lib.unescape(adres).rstrip("/"):
        return adres
    return f"{tekst} ({adres})"


# Kop, stijl, script en commentaar (ook de Outlook-conditionals) horen niet in de tekstversie.
_NIET_ZICHTBAAR = re.compile(
    r"<head\b.*?</head>|<(style|script|title)\b.*?</\1>|<!--.*?-->",
    flags=re.IGNORECASE | re.DOTALL,
)
# Onzichtbare opvultekens (o.a. de &zwnj; achter de preheader) vallen weg.
_ONZICHTBARE_TEKENS = re.compile("[\u200b\u200c\u200d\u034f\ufeff\u00ad]")


def html_to_plain_text(html: str) -> str:
    """Strip HTML tags and produce a readable plain text version.

    Een knop met ``data-plain-link`` (``_cta_button.html``) houdt zijn adres: "tekst: url",
    zodat de hoofdactie ook in de tekstversie werkt; elke andere webadres-link wordt
    "tekst (url)", een link zonder tekst (logo) valt weg. Kop (titel, CSS) en commentaar vallen
    weg; alle HTML-entiteiten worden één keer gedecodeerd, ook ``&#x27;`` en ``&quot;``.
    """
    text = _NIET_ZICHTBAAR.sub("", html)
    text = _PLAIN_LINK.sub(lambda m: f"{m.group('text').strip()}: {m.group('href')}", text)
    text = _LINK.sub(_link_als_tekst, text)
    # Replace <br> and block-level tags with newlines
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</(?:p|div|tr|li|h[1-6])>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<(?:hr)\s*/?>", "\n---\n", text, flags=re.IGNORECASE)
    # Strip remaining tags, then decode entities once (&nbsp; stays a plain space)
    text = re.sub(r"<[^>]+>", "", text)
    text = html_lib.unescape(text.replace("&nbsp;", " "))
    text = _ONZICHTBARE_TEKENS.sub("", text)
    # Collapse excessive whitespace but keep structure
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _create_email_failure_alert(
    template_name: str,
    recipient_email: str,
    tenant: Tenant | None,
    order: Order | None,
    error_detail: str,
) -> None:
    """Create an Alert for a definitively failed email.

    Catches expected database errors; unexpected errors are re-raised so
    they surface in Sentry.
    """
    if tenant is None:
        return

    link = ""
    related_object_type = ""
    related_object_id = None
    if order is not None:
        link = reverse("orders:detail", kwargs={"order_id": order.pk})
        related_object_type = "order"
        related_object_id = order.pk

    try:
        AlertService.create(
            tenant=tenant,
            alert_type=ALERT_TYPE_EMAIL_FAILED,
            title="Email niet verzonden",
            message=f"Email '{template_name}' naar {recipient_email} is mislukt: {error_detail}",
            link=link,
            related_object_type=related_object_type,
            related_object_id=related_object_id,
        )
    except DatabaseError:
        logger.exception(
            "email_failure_alert_creation_failed",
            template=template_name,
            to=recipient_email,
        )


def _alert_provider_if_worthy(
    status_code: int | None,
    tenant: Tenant | None,
    email_type: str,
    recipient_email: str,
    error_message: str,
) -> None:
    """Alarmeer platform-admin bij een provider-config/server-fout (401/403/5xx).

    Een auth-fout (bijv. een afgekeurde of verwisselde API-token) is geen
    tenant-data-probleem maar een beheerdersprobleem. Het queue-pad
    (``email_queue.tasks``) deed dit al; dit directe verzendpad (gebruikt door de
    cron-commando's) miste het, waardoor een 401 alleen als per-tenant
    ``email_failed``-alert zichtbaar was en een systemische storing dagen
    onopgemerkt bleef (incident 29 jun 2026). De alert is in zichzelf throttled
    (1/uur per status), dus de recursie via de admin-mail dempt vanzelf.
    """
    from notifications.email_queue.alerts import is_provider_alert_worthy, send_provider_alert

    if not is_provider_alert_worthy(status_code):
        return
    try:
        send_provider_alert(
            status_code=status_code or 0,
            tenant_id=tenant.pk if tenant else 0,
            mail_type=email_type,
            recipient=recipient_email,
            message=error_message,
        )
    except Exception:
        logger.exception("provider_alert_from_direct_send_failed", template=email_type)


# ---------------------------------------------------------------------------
# Render + send
# ---------------------------------------------------------------------------


def render_email(template_name: str, context: dict[str, Any]) -> tuple[str, str]:
    """
    Render an email template.

    Returns:
        (subject, html_body) tuple
    """
    subject = context.get("subject", "")
    html_body = render_to_string(template_name, context)
    return subject, html_body


def _render_in_context_language(
    template_name: str, context: dict[str, Any], communication_context: Any
) -> str:
    """HTML onder de vastgelegde taal van de context (COMMIT_77), anders de actieve taal."""
    from notifications.email_queue.render_language import presentatietaal

    taal = communication_context.language if communication_context is not None else None
    with presentatietaal(taal) if taal else nullcontext():
        return str(render_to_string(template_name, context))


def _add_context_reference(msg: EmailMultiAlternatives, communication_context: Any) -> None:
    """Zelfde koppeling als de queue (COMMIT_70): de webhook vindt zo de context terug."""
    if communication_context is None:
        return
    from notifications.provider_metadata import CONTEXT_REF_FIELD

    msg.metadata[CONTEXT_REF_FIELD] = str(communication_context.pk)  # type: ignore[attr-defined]


def send_email(
    template_name: str,
    context: dict[str, Any],
    recipient_email: str,
    subject: str | None = None,
    from_email: str | None = None,
    reply_to: str | None = None,
    tenant: Tenant | None = None,
    order: Order | None = None,
    email_type: str = "",
    order_id: int | None = None,
    invoice_id: int | None = None,
    mail_classification: str = "transactional",
    newsletter_consent_id: int | None = None,
    communication_context: Any = None,
) -> bool:
    """
    Render an email template and send it as multipart (HTML + plain text).

    Met `communication_context` (COMMIT_77) rendert de mail onder de vastgelegde taal
    van die context en draagt de providermetadata de referentie, zoals de queue; daarna
    staat de taal van het request weer zoals ervoor. Zonder context rendert hij zoals
    altijd onder de actieve taal.

    Args:
        template_name: Path to template
        context: Dict with template variables (must include 'subject' key if subject param is None)
        recipient_email: Email address of the recipient
        subject: Email subject (overrides context['subject'] if provided)
        from_email: Sender email (defaults to settings.DEFAULT_FROM_EMAIL)
        reply_to: Reply-to email address (optional)
        tenant: Tenant for failure alert (optional)
        order: Order for failure alert link (optional)

    Returns:
        True if email was sent successfully, False otherwise.
    """
    if not recipient_email:
        logger.warning("send_email called without recipient_email, skipping")
        return False

    email_subject = subject or context.get("subject", "")

    if not email_subject:
        logger.warning("email_empty_subject", template=template_name)
        return False

    if from_email:
        sender = from_email
    elif tenant:
        sender = _get_from_email(tenant)
    else:
        sender = str(settings.DEFAULT_FROM_EMAIL)
    html_body = _render_in_context_language(template_name, context, communication_context)
    html_body, inline_logo = _inline_email_logo(html_body, tenant)
    plain_body = html_to_plain_text(html_body)

    msg = EmailMultiAlternatives(
        subject=email_subject,
        body=plain_body,
        from_email=sender,
        to=[recipient_email],
        reply_to=[reply_to] if reply_to else None,
    )
    _apply_tracking(msg, email_type)
    msg.attach_alternative(html_body, "text/html")
    if inline_logo is not None:
        msg.mixed_subtype = "related"
        msg.attach(inline_logo)

    # Provider-agnostische tenant-routing (vermijdt DKIM/SPF mismatch en
    # phishing-flags). Zelfde helper als de email-queue task gebruikt.
    from notifications.mail_routing import apply_routing
    from notifications.services.provider import connection_for

    # Provider-agnostische tracking-metadata (Anymail vertaalt dit naar de
    # provider-eigen custom data; bij Mailgun komt het terug als user-variables).
    msg.metadata = {  # type: ignore[attr-defined]
        "tenant_id": str(tenant.pk) if tenant else "",
        "email_type": email_type,
        "order_id": str(order_id) if order_id is not None else "",
        "invoice_id": str(invoice_id) if invoice_id is not None else "",
    }
    _add_context_reference(msg, communication_context)
    msg.tags = [email_type] if email_type else []  # type: ignore[attr-defined]
    msg.connection = connection_for(tenant)

    from notifications.services.broadcast import record_broadcast_delivery

    for attempt in range(_RETRY_MAX):
        try:
            apply_routing(
                msg, tenant, classification=mail_classification, consent_id=newsletter_consent_id
            )
            msg.send()
            record_broadcast_delivery(msg, tenant)
            logger.info(
                "email_sent",
                template=template_name,
                subject=email_subject,
            )
            return True
        except AnymailRequestsAPIError as exc:
            if exc.status_code in _RETRY_STATUS_CODES and attempt < _RETRY_MAX - 1:
                delay = _RETRY_BASE_DELAY * (4**attempt)
                logger.warning(
                    "email_rate_limited_retrying",
                    template=template_name,
                    status_code=exc.status_code,
                    attempt=attempt + 1,
                    delay=delay,
                )
                time.sleep(delay)
                continue

            # Non-retryable status or final attempt for retryable status
            logger.error(
                "email_send_failed",
                template=template_name,
                status_code=exc.status_code,
            )
            try:
                _create_email_failure_alert(
                    template_name, recipient_email, tenant, order, f"HTTP {exc.status_code}"
                )
            except Exception:
                logger.exception("Failed to create email failure alert")
            # Naast de per-tenant alert: een 401/403/5xx ook luid naar platform-admin.
            _alert_provider_if_worthy(
                exc.status_code, tenant, email_type, recipient_email, f"HTTP {exc.status_code}"
            )
            return False
        except Exception as exc:
            logger.exception("email_send_failed", template=template_name)
            try:
                _create_email_failure_alert(template_name, recipient_email, tenant, order, str(exc))
            except Exception:
                logger.exception("Failed to create email failure alert")
            return False

    return False  # pragma: no cover


# ---------------------------------------------------------------------------
# Convenience send functions
# ---------------------------------------------------------------------------


def _send_customer_email(
    order: Order,
    email_type: str,
    template: str,
    context_builder: Callable[..., dict[str, Any]],
    **kwargs: Any,
) -> bool:
    if not order.customer_id or not order.customer.email:
        logger.warning(
            "email_skipped_no_recipient",
            email_type=email_type,
            order_number=order.order_number,
        )
        return False
    from notifications.services.communication_context import (
        directe_ordermailcontext,
        in_contexttaal,
    )

    # Zelfde taal als de queue (74C001): onderwerp, context en HTML in de taal van de order.
    mailcontext = directe_ordermailcontext(order, email_type, order.customer.email)
    with in_contexttaal(mailcontext):
        context = context_builder(order, **kwargs)
    return send_email(
        template_name=template,
        context=context,
        recipient_email=order.customer.email,
        tenant=order.tenant,
        order=order,
        email_type=email_type,
        order_id=order.pk,
        communication_context=mailcontext,
    )


def send_order_confirmation(order: Order) -> bool:
    return _send_customer_email(
        order,
        "order_confirmation",
        bevestiging_template(order),
        build_order_confirmation_context,
    )


def send_new_order_notification(order: Order) -> bool:
    """Send new order notification to bakery.

    Respects tenant's notification_preference: only sends email when
    preference is 'email' or 'both' (not 'inbox').
    """
    tenant = order.tenant

    bakery_email = tenant.notification_email or settings.BAKERY_NOTIFICATION_EMAIL
    if not bakery_email:
        logger.warning(
            "Cannot send new order notification: no tenant or global notification email configured"
        )
        return False

    if not _should_send_baker_email(tenant):
        logger.info(
            "baker_email_skipped",
            order_number=order.order_number,
            notification_preference=tenant.notification_preference,
        )
        return False

    context = build_new_order_bakery_context(order)
    return send_email(
        template_name="emails/baker_new_order.html",
        context=context,
        recipient_email=bakery_email,
        tenant=order.tenant,
        order=order,
        email_type="bakery_new_order",
        order_id=order.pk,
    )


def _retry_url_of_default(order: Order, retry_url: str) -> str:
    """Vul de betaallink aan als de caller er geen meegaf.

    De mail-templates tonen de knop alleen `{% if retry_url %}`, dus een lege
    string betekent een betaalherinnering zonder betaalknop. Dat gebeurde bij
    de resend uit de backoffice (`resend.py`), die de send-functies met alleen
    een order aanroept. Vangnet, geen vervanging: callers die de URL al kennen
    houden de hunne.
    """
    if retry_url:
        return retry_url
    from orders.services.order_pay_page import build_order_pay_url

    return build_order_pay_url(order)


def send_payment_failed(order: Order, retry_url: str = "") -> bool:
    return _send_customer_email(
        order,
        "payment_failed",
        "emails/payment_failed.html",
        build_payment_failed_context,
        retry_url=_retry_url_of_default(order, retry_url),
    )


def send_checkout_reminder(order: Order, retry_url: str = "") -> bool:
    return _send_customer_email(
        order,
        "checkout_reminder",
        "emails/checkout_reminder.html",
        build_checkout_reminder_context,
        retry_url=_retry_url_of_default(order, retry_url),
    )


def send_payment_reminder(order: Order, retry_url: str = "") -> bool:
    return _send_customer_email(
        order,
        "payment_reminder",
        "emails/payment_reminder.html",
        build_payment_reminder_context,
        retry_url=_retry_url_of_default(order, retry_url),
    )


def send_order_cancelled(order: Order) -> bool:
    return _send_customer_email(
        order,
        "order_cancelled",
        "emails/order_cancelled.html",
        build_order_cancelled_context,
    )


def send_pickup_date_changed(order: Order, old_date: date | None = None) -> bool:
    return _send_customer_email(
        order,
        "pickup_date_changed",
        "emails/pickup_date_changed.html",
        build_pickup_date_changed_context,
        old_date=old_date,
    )


def send_pickup_location_changed(
    order: Order,
    old_location_name: str = "",
) -> bool:
    return _send_customer_email(
        order,
        "pickup_location_changed",
        "emails/pickup_location_changed.html",
        build_pickup_location_changed_context,
        old_location_name=old_location_name,
    )


def send_order_modified(order: Order) -> bool:
    """Send 'bestelling aangepast' email with full order overview.

    Used when order lines are added/updated or other modifications are made.
    Not for pickup date changes (those use send_pickup_date_changed).
    """
    return _send_customer_email(
        order,
        "order_modified",
        "emails/order_modified.html",
        build_order_modified_context,
    )


def send_ready_for_pickup(order: Order) -> bool:
    from gifts.services.mail_policy import order_gets_mail

    if not order_gets_mail(order, "ready_for_pickup"):
        return False
    return _send_customer_email(
        order,
        "ready_for_pickup",
        "emails/ready_for_pickup.html",
        build_ready_for_pickup_context,
    )


def send_order_shipped(order: Order) -> bool:
    return _send_customer_email(
        order,
        "order_shipped",
        "emails/order_shipped.html",
        build_order_shipped_context,
    )


def send_onboarding_test_email(tenant: Tenant, email: str) -> bool:
    """Stuur een test-mail naar het notificatie-adres uit de bedrijfsstap.

    Waarheids-contract: verstuurt precies één mail naar ``email`` via de gewone
    ``send_email``-route (dus met tenant-routing en het gedeelde From-domein),
    zodat de bakker kan bevestigen dat z'n adres klopt. Geeft ``True`` bij
    succesvol versturen, ``False`` bij een leeg adres of een verzendfout
    (fail-soft: de caller mag hierop nooit de onboarding blokkeren).
    """
    if not email:
        return False

    from branding.models import BrandKit

    context = _build_brand_context(tenant, BrandKit.load(tenant))
    context["subject"] = "Test: zo komen je bestellingen straks binnen"
    return send_email(
        template_name="notifications/onboarding_test_email.html",
        context=context,
        recipient_email=email,
        tenant=tenant,
        email_type="onboarding_test",
    )


def is_new_customer(order: Order) -> bool:
    """Check if this is the customer's first order.

    Only completed/ready orders count as previous orders.
    """
    from orders.models import Order as OrderModel

    return (
        not OrderModel.objects.filter(
            customer=order.customer,
            status__in=["completed", "ready_pickup", "ready_shipping"],
        )
        .exclude(pk=order.pk)
        .exists()
    )
