from __future__ import annotations

import hashlib
import hmac
import time
import zlib
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.utils import timezone
from django.utils.translation import gettext

from alerts.models import Alert
from alerts.services import AlertService
from core.logging import get_logger
from core.models import Tenant
from core.services.platform_contact import platform_contact
from customers.models import Customer
from orders.models import Order
from orders.models.invoice import Invoice

from .bounce_classification import BounceClassification, classify_bounce
from .constants import EMAIL_TYPES
from .models import BounceRetry, EmailDeliveryLog
from .services.bounce_retry import RETRY_SCHEDULE, handle_bounce_for_retry

logger = get_logger(__name__)

# Hoogstens een pushmail per etmaal per adres+mailtype. Kort genoeg om een
# terugkerend probleem te blijven melden, lang genoeg om geen inbox te vullen.
PUSH_MAIL_THROTTLE = timedelta(hours=24)


def verify_mailgun_signature(signature_data: dict[str, str]) -> bool:
    """Verify Mailgun webhook signature via HMAC-SHA256.

    Checks:
    - HMAC-SHA256 of {timestamp}{token} matches signature
    - Timestamp is not older than 5 minutes (replay protection)
    """
    signing_key = settings.MAILGUN_WEBHOOK_SIGNING_KEY
    if not signing_key:
        return False

    timestamp = signature_data.get("timestamp", "")
    token = signature_data.get("token", "")
    signature = signature_data.get("signature", "")

    if not all([timestamp, token, signature]):
        return False

    # Replay protection: reject if timestamp older than 5 minutes
    try:
        ts = int(timestamp)
    except (ValueError, TypeError):
        return False

    if abs(time.time() - ts) > 300:
        return False

    expected = hmac.new(
        key=signing_key.encode(),
        msg=f"{timestamp}{token}".encode(),
        digestmod=hashlib.sha256,
    ).hexdigest()

    return hmac.compare_digest(expected, signature)


def extract_sender_domain(sender: str) -> str:
    """Extract the domain part from an email address."""
    if "@" in sender:
        return sender.rsplit("@", 1)[1]
    return ""


def _dedup_id(key: str) -> int:
    """Hash a string to a positive integer for Alert.related_object_id."""
    return zlib.crc32(key.encode()) & 0x7FFFFFFF


def _get_email_label(email_type: str) -> str:
    """Get Dutch label for an email type.

    Falls back to STATUS_LABELS for legacy records that stored the order
    status code as email_type (e.g. "ready_for_pickup").
    """
    info = EMAIL_TYPES.get(email_type)
    if info:
        return info["label"]
    # Fallback: some older records store the order status as email_type
    from core.constants import STATUS_LABELS

    label = STATUS_LABELS.get(email_type)
    if label:
        return label
    return email_type or "Email"


def _maybe_notify_baker(
    tenant: Tenant,
    recipient: str,
    email_type: str,
    order: Order | None,
    reason: str,
    is_complaint: bool = False,
    log: EmailDeliveryLog | None = None,
) -> None:
    """Send push email to baker on high-urgency delivery failures.

    Skips when:
    - Email type urgency is not "high" (unless spam complaint)
    - tenant.notification_preference is "inbox"
    - tenant.notification_email is empty
    """
    from .context import MADEFLOW_BRAND_EXTRAS, MADEFLOW_TOKENS
    from .services import _should_send_baker_email, send_email

    # Spam complaints always warrant a push email; bounces only for high-urgency
    if not is_complaint:
        info = EMAIL_TYPES.get(email_type)
        if not info or info.get("urgency") != "high":
            return

    if not _should_send_baker_email(tenant):
        return

    baker_email = tenant.notification_email
    if not baker_email:
        return

    email_label = _get_email_label(email_type)
    order_ref = f" (bestelling #{order.order_number})" if order else _subject_ref(log)
    # log is None bij een spam-klacht zonder log-context; dan geen verwijzing.

    if is_complaint:
        subject = f"Spam melding - {recipient} - actie vereist"
    else:
        subject = f"Email niet bezorgd - {email_label}{order_ref}"

    backoffice_url = tenant.get_backoffice_url() if tenant.domain else ""

    link = ""
    if is_complaint and backoffice_url:
        customer = Customer.objects.filter(tenant=tenant, email=recipient).first()
        if customer:
            link = f"{backoffice_url}/customers/{customer.pk}/"
    elif order and backoffice_url:
        link = f"{backoffice_url}/orders/{order.pk}/"

    context: dict[str, Any] = {
        **MADEFLOW_TOKENS,
        **MADEFLOW_BRAND_EXTRAS,
        "subject": subject,
        "bakkerij_naam": "MadeFlow",
        "contact_email": platform_contact().support_email,
        "contact_phone": "",
        "tenant_address": "",
        "tenant_city": "",
        "webshop_url": "",
        "is_complaint": is_complaint,
        "email_label": email_label,
        "order_ref": order_ref,
        "recipient": recipient,
        "reason": reason,
        "cta_url": link,
    }

    try:
        send_email(
            template_name="emails/baker_email_bounce.html",
            context=context,
            recipient_email=baker_email,
            subject=subject,
            tenant=tenant,
            email_type="baker_email_bounce",
        )
    except Exception:
        logger.exception(
            "baker_push_email_failed",
            event_type="spam complaint" if is_complaint else "bounce",
            baker_email=baker_email,
        )


def create_bounce_alert(log: EmailDeliveryLog) -> None:
    """Create alert for a hard or soft bounce event."""
    try:
        _create_bounce_alert_inner(log)
    except Exception:
        logger.exception("create_bounce_alert_failed", event_id=log.mailgun_event_id)


def _build_bounce_message(
    email_label: str, recipient: str, reason: str, retry_row: BounceRetry | None
) -> str:
    """Kies de bakker-facing bounce-tekst op basis van de retry-staat.

    Loopt er een auto-retry (status SCHEDULED)? Dan een geruststellende
    "we proberen automatisch opnieuw"-tekst met poging-teller, geen bel-advies:
    het systeem lost een transiente RBL-blokkade zelf op. Anders (geen retry of
    uitgeput) de eerlijke classificatie-reden, die bij een sender-block om
    telefonisch contact vraagt.
    """
    if retry_row is not None and retry_row.status == BounceRetry.Status.SCHEDULED:
        cap = len(RETRY_SCHEDULE.get(retry_row.mail_type, []))
        return (
            f"{email_label} naar {recipient} kon nog niet bezorgd worden door een "
            f"verzendprobleem aan onze kant. We proberen de e-mail automatisch "
            f"opnieuw te versturen (poging {retry_row.attempts} van {cap}). "
            f"Je hoeft nu niets te doen."
        )
    return f"{email_label} naar {recipient} kon niet worden bezorgd: {reason}"


def _create_bounce_alert_inner(log: EmailDeliveryLog) -> None:
    recipient = log.recipient_email
    classification = classify_bounce(
        log.error_code or "",
        log.error_message or "",
        log.severity or "",
        log.mta_response or "",
    )

    # Plan de auto-retry vóór de dedup-check: ook een herhaalde bounce (terwijl de
    # vorige alert nog ongelezen is) moet de poging-teller ophogen, anders blijft
    # de ledger hangen. De service beslist zelf of het mag (alleen
    # VERZENDER_GEBLOKKEERD + resolvebaar subject); de webhook kent het schema niet.
    retry_row = handle_bounce_for_retry(
        tenant=log.tenant,
        mail_type=log.email_type,
        order_id=log.order_id,
        recipient=recipient,
        classification=classification,
        now=timezone.now(),
        communication_context=log.communication_context,
    )

    if log.event_type == EmailDeliveryLog.EventType.TEMPORARY_FAIL:
        # Een tijdelijke weigering is geen uitslag. Outlook weigert een mail
        # regelmatig op de ene inkomende server en accepteert 'm seconden later
        # op de volgende; Postmark meldt dan allebei. Meteen alarm slaan levert
        # dan een melding over post die gewoon is aangekomen. Wachten tot de
        # bezorging alsnog binnenkomt (dan onderdrukken we, zie
        # suppress_pending_alerts_for_delivery) of tot de sweep vaststelt dat
        # die niet meer komt (confirm_pending_bounce_alerts).
        #
        # De retry hierboven is wel meteen gepland: die is tijdgevoelig en
        # onafhankelijk van de vraag of we de bakker lastigvallen.
        from .services.pending_bounce_alerts import already_delivered

        # De bezorging kan er al zijn: de twee events komen in willekeurige
        # volgorde binnen. Dan is er niets om op te wachten.
        log.alert_state = (
            EmailDeliveryLog.AlertState.SUPPRESSED
            if already_delivered(log)
            else EmailDeliveryLog.AlertState.PENDING
        )
        log.save(update_fields=["alert_state"])
        return

    emit_bounce_alert(log, classification=classification, retry_row=retry_row)


def emit_bounce_alert(
    log: EmailDeliveryLog,
    *,
    classification: BounceClassification | None = None,
    retry_row: BounceRetry | None = None,
) -> None:
    """Meld een bounce: belregel, pushmail, en zo nodig het klant-adres flaggen.

    Wordt direct aangeroepen bij een harde bounce (die komt nooit alsnog aan) en
    uitgesteld door de sweep bij een tijdelijke. Classificatie en retry-rij
    worden opnieuw bepaald als ze niet worden meegegeven, zodat de sweep alleen
    de log-rij hoeft te kennen.
    """
    recipient = log.recipient_email
    email_label = _get_email_label(log.email_type)
    if classification is None:
        classification = classify_bounce(
            log.error_code or "",
            log.error_message or "",
            log.severity or "",
            log.mta_response or "",
        )
    if retry_row is None:
        retry_row = BounceRetry.objects.filter(
            tenant=log.tenant,
            mail_type=log.email_type,
            recipient__iexact=recipient,
            status=BounceRetry.Status.SCHEDULED,
        ).first()
    reason = classification.reason

    dedup_key = _dedup_id(f"{recipient}:{log.email_type}")

    # Twee losse remmen, met opzet verschillend afgesteld.
    #
    # De bel in de backoffice: geen tweede regel zolang de vorige ongelezen is.
    # Dat houdt de lijst kort en is prima, want een ongelezen melding staat er
    # nog.
    #
    # De pushmail naar de bakker: hoogstens een per etmaal per adres+mailtype.
    # Die stond vroeger achter dezelfde rem, en dat was fout: de functie
    # returnde bij een ongelezen melding en sloeg de mail daarmee ook over. Een
    # klant die structureel onbereikbaar is gaf dan precies een signaal en
    # daarna nooit meer, tot iemand die ene melding toevallig las.
    seen_alerts = Alert.objects.filter(
        tenant=log.tenant,
        related_object_type="email",
        related_object_id=dedup_key,
    )
    alert_is_duplicate = seen_alerts.filter(is_read=False).exists()
    recently_mailed = seen_alerts.filter(
        created_at__gte=timezone.now() - PUSH_MAIL_THROTTLE
    ).exists()

    if not alert_is_duplicate:
        _create_bounce_alert_row(log, dedup_key, email_label, reason, retry_row)

    if not recently_mailed:
        # tenant-unscoped: order_id uit tenant-gebonden EmailDeliveryLog
        order = Order.objects.filter(pk=log.order_id).first() if log.order_id else None
        _maybe_notify_baker(
            tenant=log.tenant,
            recipient=recipient,
            email_type=log.email_type,
            order=order,
            reason=reason,
            log=log,
        )

    _flag_customer_if_needed(log, classification, recipient, reason)

    log.alert_state = EmailDeliveryLog.AlertState.ALERTED
    log.save(update_fields=["alert_state"])


def _subject_ref(log: EmailDeliveryLog | None) -> str:
    """De verwijzing achter de meldingstitel, met het nummer dat de bakker kent.

    log.order_id en log.invoice_id zijn interne database-sleutels. Die stonden
    letterlijk in de melding ("bestelling #21101"), een nummer dat nergens in de
    backoffice of op een factuur terugkomt, dus onvindbaar voor wie de melding
    leest. Nu het ordernummer (order 2026-1370) of factuurnummer, met de sleutel
    als terugval als de rij intussen weg is.
    """
    if log is None:
        return ""
    if log.order_id:
        order = Order.objects.filter(tenant=log.tenant, pk=log.order_id).first()
        return f" (bestelling #{order.order_number if order else log.order_id})"
    if log.invoice_id:
        invoice = Invoice.objects.filter(tenant=log.tenant, pk=log.invoice_id).first()
        return f" (factuur #{invoice.invoice_number if invoice else log.invoice_id})"
    return ""


def _create_bounce_alert_row(
    log: EmailDeliveryLog,
    dedup_key: int,
    email_label: str,
    reason: str,
    retry_row: BounceRetry | None,
) -> None:
    """Schrijf de melding voor in de backoffice-bel."""
    recipient = log.recipient_email

    order_ref = _subject_ref(log)

    is_hard = log.event_type == EmailDeliveryLog.EventType.PERMANENT_FAIL

    title = f"Email niet bezorgd - {email_label}{order_ref}"
    message = _build_bounce_message(email_label, recipient, reason, retry_row)

    # Link to order or invoice via tenant backoffice URL
    backoffice_url = log.tenant.get_backoffice_url() if log.tenant.domain else ""
    link = ""
    if log.order_id:
        link = f"{backoffice_url}/orders/{log.order_id}/"
    elif log.invoice_id:
        link = f"{backoffice_url}/facturen/{log.invoice_id}/"

    alert_type = "email_hard_bounce" if is_hard else "email_soft_bounce"

    AlertService.create(
        tenant=log.tenant,
        alert_type=alert_type,
        title=title[:200],
        message=message,
        link=link,
        related_object_type="email",
        related_object_id=dedup_key,
    )


def _flag_customer_if_needed(
    log: EmailDeliveryLog,
    classification: BounceClassification,
    recipient: str,
    reason: str,
) -> None:
    """Markeer het klantadres als ongeldig, maar alleen als dat echt zo is.

    Uitsluitend bij ADRES_ONGELDIG. Een RBL- of blocklist-bounce laat het adres
    met rust: dat ligt aan onze verzendkant. Zie de volgorde in classify_bounce.
    """
    if not classification.flags_customer:
        return
    customer = Customer.objects.filter(tenant=log.tenant, email=recipient).first()
    if customer:
        customer.email_invalid = True
        customer.email_invalid_reason = reason
        customer.email_invalid_at = timezone.now()
        customer.save(update_fields=["email_invalid", "email_invalid_reason", "email_invalid_at"])


def create_spam_complaint_alert(log: EmailDeliveryLog) -> None:
    """Create alert for a spam complaint event."""
    try:
        _create_spam_complaint_alert_inner(log)
    except Exception:
        logger.exception("create_spam_complaint_alert_failed", event_id=log.mailgun_event_id)


def _create_spam_complaint_alert_inner(log: EmailDeliveryLog) -> None:
    recipient = log.recipient_email
    email_label = _get_email_label(log.email_type)

    dedup_key = _dedup_id(recipient)

    # Deduplication
    if Alert.objects.filter(
        tenant=log.tenant,
        related_object_type="email_complaint",
        related_object_id=dedup_key,
        is_read=False,
    ).exists():
        return

    # Look up customer for phone number and link
    customer = Customer.objects.filter(tenant=log.tenant, email=recipient).first()

    phone = customer.phone if customer else ""

    order_ref = ""
    if log.order_id:
        order_ref = _subject_ref(log)

    if phone:
        contact_stap = f"1. Neem telefonisch contact op ({phone})"
    else:
        contact_stap = "1. Neem contact op met de klant (niet via email)"

    message = (
        f'{recipient} heeft je email "{email_label}{order_ref}" als spam gemarkeerd.\n'
        f"\n"
        f"Wat je moet doen:\n"
        f"{contact_stap}\n"
        f"2. Vraag of dit per ongeluk was\n"
        f"3. Zo ja: vraag de klant om de email in de spamfolder te markeren als 'geen spam'\n"
        f"4. Zo nee: zet herinneringen uit voor deze klant via de klantpagina\n"
        f"\n"
        f"Waarom dit belangrijk is: als meerdere klanten je email als spam markeren,"
        f" gaan je emails bij alle klanten in de spamfolder terechtkomen."
    )

    # Link to customer via tenant backoffice URL
    backoffice_url = log.tenant.get_backoffice_url() if log.tenant.domain else ""
    link = ""
    if customer and backoffice_url:
        link = f"{backoffice_url}/customers/{customer.pk}/"

    AlertService.create(
        tenant=log.tenant,
        alert_type="email_spam_complaint",
        title="Spam melding - actie vereist",
        message=message,
        link=link,
        related_object_type="email_complaint",
        related_object_id=dedup_key,
    )

    # Push email to baker — spam complaints always warrant immediate notification
    # tenant-unscoped: order_id uit tenant-gebonden EmailDeliveryLog
    order = Order.objects.filter(pk=log.order_id).first() if log.order_id else None
    _maybe_notify_baker(
        tenant=log.tenant,
        recipient=recipient,
        email_type=log.email_type,
        order=order,
        reason="Spam melding",
        is_complaint=True,
        log=log,
    )


# Factuur-mailtypes: die worden opnieuw verstuurd via het factuur-eigen pad
# (invoice_send, force), niet via de order-mail-resend. Zie _resend_kind.
_INVOICE_EMAIL_TYPES = frozenset({"invoice", "invoice_send"})


def _resend_kind(email_type: str, invoice_id: int | None) -> str | None:
    """Bepaal langs welk pad deze mailrij opnieuw verstuurd kan worden.

    - ``"order"``: order-mail-resend (``/orders/<id>/resend-email/``), enkel voor
      types in ``RESENDABLE_EMAIL_TYPES``.
    - ``"invoice"``: factuur-eigen force-resend (``invoice_send``), enkel als er
      ook een ``invoice_id`` bij de rij hoort.
    - ``None``: niet opnieuw verstuurbaar -> geen knop (voorkomt de dode-knop-bug
      waarbij een niet-resendable type een 400 "ongeldige keuze" opleverde).
    """
    from notifications.services.resend import RESENDABLE_EMAIL_TYPES

    if email_type in RESENDABLE_EMAIL_TYPES:
        return "order"
    if email_type in _INVOICE_EMAIL_TYPES and invoice_id is not None:
        return "invoice"
    return None


def get_delivery_status_for_order(order_id: int) -> list[dict[str, Any]]:
    """Get delivery status for all emails related to an order."""
    # tenant-unscoped: order_id reeds tenant-gevalideerd door callers
    logs = EmailDeliveryLog.objects.filter(order_id=order_id).order_by("created_at")
    result: list[dict[str, Any]] = []
    for log in logs:
        error = ""
        if log.event_type in (
            EmailDeliveryLog.EventType.PERMANENT_FAIL,
            EmailDeliveryLog.EventType.TEMPORARY_FAIL,
        ):
            error = classify_bounce(
                log.error_code or "",
                log.error_message or "",
                log.severity or "",
                log.mta_response or "",
            ).reason
        result.append(
            {
                "email_type": gettext(_get_email_label(log.email_type)),
                "email_type_key": log.email_type,
                "event_type": log.event_type,
                "recipient": log.recipient_email,
                "timestamp": log.created_at,
                "error": error,
                "is_delivered": log.event_type == EmailDeliveryLog.EventType.DELIVERED,
                "is_failure": log.event_type
                in (
                    EmailDeliveryLog.EventType.PERMANENT_FAIL,
                    EmailDeliveryLog.EventType.TEMPORARY_FAIL,
                    EmailDeliveryLog.EventType.COMPLAINED,
                ),
                "resend_kind": _resend_kind(log.email_type, log.invoice_id),
                "invoice_id": log.invoice_id,
            }
        )
    return result


def resolve_tenant(user_variables: dict[str, str], sender_domain: str) -> Tenant | None:
    """Resolve tenant from webhook event data.

    Strategy:
    1. Primary: tenant_id from user-variables (custom headers set in commit 02)
    2. Fallback: match sender domain against Tenant.mailgun_domain
    """
    # Primary: tenant_id from user-variables
    tenant_id = user_variables.get("tenant_id")
    if tenant_id:
        try:
            return Tenant.objects.get(pk=int(tenant_id))
        except (Tenant.DoesNotExist, ValueError, TypeError):
            pass

    # Fallback: match sender domain
    if sender_domain:
        tenant = Tenant.objects.filter(mailgun_domain=sender_domain).first()
        if tenant:
            return tenant

    return None
