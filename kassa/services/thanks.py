"""Read-side van de QR-bedankpagina: token -> state + render-context.

De view (`kassa.views.qr_thanks`) en de tests delen `resolve_thanks_context`.
States volgen het patroon van `shop/views/status.py::payment_return`:
paid -> volle weergave; pending -> wachten met auto-verversen (gecapt op
~2 minuten, server-side tijdsdrempel); failed/cancelled/expired -> nette
mislukt-kaart; onbekend token -> not_found (404-kaart, geen enumeratie-info).

GEEN PII: de context bevat alleen bon-data (via ``build_receipt_context``),
afhaaldatum/-tijd en branding-media. Nooit klantnaam/adres/e-mail.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from django.utils import timezone

from branding.services import effective_review_url, effective_thanks_media
from core.logging import get_logger
from orders.models import Order
from orders.services.receipt import build_receipt_context, enqueue_receipt
from payments.methode_naam import mollie_methode_naam

if TYPE_CHECKING:
    from datetime import date, datetime, time

    from core.models import Tenant
    from payments.models import Payment

logger = get_logger(__name__)

# Wachten-staat: elke 5s verversen, na 2 minuten stoppen ("duurt langer").
PENDING_REFRESH_SECONDS = 5
PENDING_MAX_AGE = timedelta(minutes=2)

_FINAL_FAILED_STATUSES = ("failed", "cancelled", "expired")


class ReceiptMailError(Exception):
    """Bon-mail geweigerd of mislukt (fail-closed)."""


@dataclass(frozen=True)
class ThanksContext:
    """Render-context voor de bedankpagina. Eén state, de rest optioneel."""

    state: str  # "paid" | "pending" | "pending_slow" | "failed" | "not_found"
    receipt: dict[str, Any] | None = None
    receipt_email: str = ""
    paid_at: datetime | None = None
    paid_method_label: str = ""
    pickup_date: date | None = None
    pickup_time_start: time | None = None
    video_url: str = ""
    image_url: str = ""
    poster_url: str = ""
    logo_url: str = ""
    review_url: str = ""
    refresh_seconds: int = 0
    extra: dict[str, Any] = field(default_factory=dict)


def _method_label(payment: Payment) -> str:
    return mollie_methode_naam(payment.method)


def _media_urls(tenant: Tenant) -> tuple[str, str, str, str]:
    """Dunne wrapper rond ``effective_thanks_media`` (branding.services).

    Houdt de tuple-vorm voor de bestaande callers in deze module; de keten zelf
    (thanks_video -> welcome_image -> logo, met gif -> <img>) leeft nu herbruikbaar
    in branding zodat ook de webshop-bevestigingspagina hem gebruikt. Gedrag identiek.
    """
    media = effective_thanks_media(tenant)
    return media.video_url, media.image_url, media.poster_url, media.logo_url


def resolve_thanks_context(plain_token: str, tenant: Tenant) -> ThanksContext:
    """Bepaal de bedankpagina-state voor een tracking-token, tenant-scoped."""
    from payments.services import PaymentService

    order = Order.get_by_tracking_token(plain_token, tenant)
    if order is None:
        _, _, _, logo_url = _media_urls(tenant)
        return ThanksContext(state="not_found", logo_url=logo_url)

    payment = order.payments.order_by("-created_at").first()
    if payment is None:
        _, _, _, logo_url = _media_urls(tenant)
        return ThanksContext(state="failed", logo_url=logo_url)

    if payment.status != "paid" and payment.status not in _FINAL_FAILED_STATUSES:
        # Pending/open: eenmalige Mollie-check, zoals payment_return.
        if payment.mollie_payment_id:
            try:
                payment = PaymentService(tenant=tenant).process_webhook(payment.mollie_payment_id)
            except Exception:
                logger.warning("kassa_thanks_mollie_check_failed", exc_info=True, order_id=order.pk)

    if payment.status in _FINAL_FAILED_STATUSES:
        _, _, _, logo_url = _media_urls(tenant)
        return ThanksContext(state="failed", logo_url=logo_url)

    if payment.status != "paid":
        # Nog steeds pending: vers -> auto-verversen; oud -> stoppen met
        # verversen en de duurt-langer-melding tonen (cap zonder user-input).
        age = timezone.now() - payment.created_at
        _, _, _, logo_url = _media_urls(tenant)
        if age > PENDING_MAX_AGE:
            return ThanksContext(state="pending_slow", logo_url=logo_url)
        return ThanksContext(
            state="pending", refresh_seconds=PENDING_REFRESH_SECONDS, logo_url=logo_url
        )

    video_url, image_url, poster_url, logo_url = _media_urls(tenant)
    review_url, _bron = effective_review_url(tenant)
    return ThanksContext(
        state="paid",
        receipt=build_receipt_context(order),
        receipt_email=order.receipt_email or "",
        paid_at=timezone.localtime(payment.paid_at) if payment.paid_at else None,
        paid_method_label=_method_label(payment),
        pickup_date=order.pickup_date if order.fulfilment_type == "pickup" else None,
        pickup_time_start=(order.pickup_time_start if order.fulfilment_type == "pickup" else None),
        video_url=video_url,
        image_url=image_url,
        poster_url=poster_url,
        logo_url=logo_url,
        review_url=review_url,
    )


def mail_receipt(order: Order, email: str) -> str:
    """Mail de bon naar *email*, fail-closed. Returns "sent" of "already_sent".

    Twee-lagen-regel (ADR-0002 R2): de Form valideert het adres aan de
    buitendeur; dit is het vangnet. Guards:
    1. BETAALD-GUARD: alleen bij een order met een paid Payment.
    2. DEDUPE: ``order.receipt_email`` gevuld = de bon is al aangenomen (door
       de kassa-flow of een eerdere klik) -> geen tweede mail. De async
       Mailgun-log (EmailDeliveryLog) is hier bewust NIET de bron: die wordt
       pas door de webhook gevuld en dedupet dus niet synchroon.

    De bon gaat via de queue (garantie + dead-letter); ``order.receipt_email``
    wordt gezet zodra de bon is aangenomen (de queue garandeert de aflevering).
    De respons verklapt niets over bestaande adressen (geen enumeratie).
    """
    if not order.payments.filter(status="paid").exists():
        raise ReceiptMailError("Bon-mail alleen bij een betaalde order.")
    if order.receipt_email:
        return "already_sent"
    enqueue_receipt(order, email)
    order.receipt_email = email
    order.save(update_fields=["receipt_email", "updated_at"])
    return "sent"
